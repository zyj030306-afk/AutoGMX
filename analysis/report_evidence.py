"""Qt-free production boundary for frozen report-summary evidence.

The report renderer may still receive the historical ``standard`` mapping for
descriptive compatibility. Scientific summary values cross this module only
after they agree with a current outcome, materialized role evidence, the actual
reader state, and the bytes on disk.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath, PureWindowsPath

from workflow.file_identity import StrongFileIdentityRegistry, current_strong_file_identity
from analysis.trajectory_roles import METRIC_TRAJECTORY_ROLES


_RECORD_FIELDS = {
    "schema_version", "available", "reason", "run_id", "execution_id",
    "outcome_id", "analysis", "target", "result_key", "result_status",
    "pca_diagnostics", "pca_diagnostics_reason", "trajectory_capability",
    "trajectory_capability_reason", "frame_sources",
}
_SOURCE_FIELDS = {
    "outcome_id", "analysis", "target", "status", "trajectory_role",
    "trajectory_path", "trajectory_sha256", "actual_frame_count",
    "actual_reader_status", "sampling_policy", "derived_source", "result_key",
}
_CAPABILITY_FIELDS = {
    "schema_version", "stage", "reference_mode", "selected_frame_count",
    "role_frame_counts", "is_single_frame", "has_temporal_variation",
    "capabilities",
}
_CAPABILITY_ITEM_FIELDS = {
    "status", "reason", "frame_count", "trajectory_role", "temporal_semantics",
}
_SOURCE_ROLES = tuple(sorted(set(METRIC_TRAJECTORY_ROLES.values())))
_CAPABILITY_ROLES = (*_SOURCE_ROLES, "heavy")


def _json_safe(value):
    """Copy only finite JSON values; never retain caller-owned references."""
    if isinstance(value, Mapping):
        if any(not isinstance(key, str) for key in value):
            raise ValueError("non-string evidence key")
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if value is None or type(value) in (str, bool, int):
        return value
    if type(value) is float and value == value and abs(value) != float("inf"):
        return value
    raise ValueError(f"non-JSON evidence value: {type(value).__name__}")


def _outcome_id(outcome: Mapping) -> str:
    return str(outcome.get("id") or f"{outcome.get('analysis')}:{outcome.get('target') or 'system'}")


def _resolved_path(value) -> Path | None:
    if not isinstance(value, (str, Path)) or not str(value):
        return None
    try:
        return Path(str(value)).resolve(strict=True)
    except OSError:
        return None


def _count(value) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _status(record: Mapping) -> str:
    return str(record.get("time_axis_status") or record.get("reader_status")
               or record.get("actual_reader_status") or "UNAVAILABLE").upper()


def _materialized_candidates(trajectory_roles, heavy_sampling):
    candidates = []
    if isinstance(trajectory_roles, Mapping):
        for role, raw in trajectory_roles.items():
            if isinstance(raw, Mapping):
                candidates.append({
                    "role": str(role), "path": raw.get("path"), "sha256": raw.get("sha256"),
                    "frame_count": raw.get("frame_count"), "reader_status": _status(raw),
                    "capability_role": str(role),
                })
    if isinstance(heavy_sampling, Mapping):
        actual = heavy_sampling.get("actual_sampling")
        if isinstance(actual, Mapping):
            candidates.append({
                "role": "aligned", "path": heavy_sampling.get("trajectory"),
                "sha256": None, "frame_count": actual.get("frame_count"),
                "reader_status": _status(actual),
                "capability_role": "heavy",
            })
    return candidates


def _verified_materialized(candidate: Mapping, hash_cache: StrongFileIdentityRegistry) -> dict | None:
    path = _resolved_path(candidate.get("path"))
    count = _count(candidate.get("frame_count"))
    if path is None or not path.is_file() or _status(candidate) != "OK" or count is None:
        return None
    try:
        # Includes a post-read identity check and NTFS ChangeTime, so equal
        # size/restored mtime cannot conceal a replacement during this build.
        actual_hash = hash_cache.sha256(path)
    except OSError:
        return None
    recorded_hash = candidate.get("sha256")
    if recorded_hash is not None and recorded_hash != actual_hash:
        return None
    return {
        "role": str(candidate.get("role") or ""), "path": str(path),
        "sha256": actual_hash, "frame_count": count, "reader_status": "OK",
        "capability_role": str(candidate.get("capability_role") or candidate.get("role") or ""),
    }


def _outcome_trace_binding(outcome: Mapping) -> tuple[str, Path | None, str | None]:
    provenance = outcome.get("provenance")
    provenance = provenance if isinstance(provenance, Mapping) else {}
    parameters = provenance.get("parameters")
    parameters = parameters if isinstance(parameters, Mapping) else {}
    policy = provenance.get("trajectory_policy")
    policy = policy if isinstance(policy, Mapping) else {}
    role = str(parameters.get("trajectory_role") or outcome.get("trajectory_role")
               or policy.get("metric_trajectory_role") or "")
    path = _resolved_path(parameters.get("trajectory_path") or policy.get("metric_trajectory_path"))
    digest = parameters.get("trajectory_sha256") or policy.get("metric_trajectory_sha256")
    return role, path, str(digest) if isinstance(digest, str) else None


def _unavailable(reason, *, run_id, execution_id, outcome_id, outcome):
    return {
        "schema_version": 1, "available": False, "reason": str(reason),
        "run_id": str(run_id or ""), "execution_id": str(execution_id or ""),
        "outcome_id": outcome_id, "analysis": str(outcome.get("analysis") or ""),
        "target": str(outcome.get("target") or "system"),
    }


def _verified_capability(profile, trajectory_roles, heavy_sampling, hash_cache):
    if not isinstance(profile, Mapping) or profile.get("stage") != "realized":
        return None, "capability_not_realized"
    verified_by_role = {}
    for raw in _materialized_candidates(trajectory_roles, heavy_sampling):
        verified = _verified_materialized(raw, hash_cache)
        if verified is None:
            continue
        role = verified["capability_role"]
        existing = verified_by_role.get(role)
        if existing is not None and existing != verified:
            return None, "capability_role_conflict"
        verified_by_role[role] = verified
    aligned = verified_by_role.get("aligned")
    selected = profile.get("selected_frame_count")
    if aligned is None or _count(selected) != aligned["frame_count"]:
        return None, "capability_count_mismatch"
    recorded_counts = profile.get("role_frame_counts")
    if not isinstance(recorded_counts, Mapping):
        return None, "capability_schema_invalid"
    role_counts = {}
    for role, evidence in verified_by_role.items():
        recorded = recorded_counts.get(role, selected if role == "aligned" else None)
        if _count(recorded) == evidence["frame_count"]:
            role_counts[role] = evidence["frame_count"]
    capabilities = {}
    raw_capabilities = profile.get("capabilities")
    if isinstance(raw_capabilities, Mapping):
        for name, item in raw_capabilities.items():
            if not isinstance(name, str) or not isinstance(item, Mapping):
                continue
            role = str(item.get("trajectory_role") or "")
            actual = role_counts.get(role, selected if role == "aligned" else None)
            if actual is None or _count(item.get("frame_count")) != actual:
                continue
            capabilities[name] = {key: _json_safe(item.get(key))
                                  for key in _CAPABILITY_ITEM_FIELDS}
    return {
        "schema_version": 1, "stage": "realized",
        "reference_mode": str(profile.get("reference_mode") or ""),
        "selected_frame_count": selected, "role_frame_counts": role_counts,
        "is_single_frame": selected == 1, "has_temporal_variation": selected >= 2,
        "capabilities": capabilities,
    }, ""


def build_bound_report_evidence(*, standard: Mapping, outcomes: Sequence[Mapping],
                                trajectory_capability: Mapping | None,
                                frame_sources: Sequence[Mapping], run_id: str,
                                execution_id: str,
                                trajectory_roles: Mapping | None = None,
                                heavy_sampling: Mapping | None = None,
                                ) -> dict[str, dict[str, object]]:
    """Build conservative per-outcome records from materialized source evidence."""
    if not isinstance(standard, Mapping):
        raise TypeError("standard must be a mapping")
    if (not isinstance(outcomes, Sequence) or isinstance(outcomes, (str, bytes))
            or not isinstance(frame_sources, Sequence) or isinstance(frame_sources, (str, bytes))):
        raise TypeError("outcomes and frame_sources must be sequences")
    rows = [row for row in frame_sources if isinstance(row, Mapping)]
    hash_cache = current_strong_file_identity() or StrongFileIdentityRegistry()
    capability, capability_reason = _verified_capability(
        trajectory_capability, trajectory_roles, heavy_sampling, hash_cache,
    )
    candidates = _materialized_candidates(trajectory_roles, heavy_sampling)
    result = {}
    duplicates = set()
    for outcome in outcomes:
        if not isinstance(outcome, Mapping):
            continue
        oid = _outcome_id(outcome)
        if oid in result:
            duplicates.add(oid)
            result[oid] = _unavailable(
                "duplicate_outcome_id", run_id=run_id, execution_id=execution_id,
                outcome_id=oid, outcome=outcome,
            )
            continue
        if not run_id or not execution_id:
            result[oid] = _unavailable(
                "missing_lineage", run_id=run_id, execution_id=execution_id,
                outcome_id=oid, outcome=outcome,
            )
            continue
        if (outcome.get("run_id") not in (None, run_id)
                or outcome.get("execution_id") not in (None, execution_id)):
            result[oid] = _unavailable(
                "missing_lineage", run_id=run_id, execution_id=execution_id,
                outcome_id=oid, outcome=outcome,
            )
            continue
        matches = [row for row in rows if row.get("outcome_id") == oid]
        reason = ("missing_frame_source" if not matches else
                  "ambiguous_source_role_or_path" if len(matches) != 1 else "")
        if reason:
            result[oid] = _unavailable(
                reason, run_id=run_id, execution_id=execution_id,
                outcome_id=oid, outcome=outcome,
            )
            continue
        source = matches[0]
        if (str(source.get("analysis") or "") != str(outcome.get("analysis") or "")
                or str(source.get("target") or "") != str(outcome.get("target") or "")):
            result[oid] = _unavailable(
                "outcome_source_mismatch", run_id=run_id, execution_id=execution_id,
                outcome_id=oid, outcome=outcome,
            )
            continue
        if str(source.get("actual_reader_status") or "").upper() != "OK":
            result[oid] = _unavailable(
                "actual_reader_status_not_ok", run_id=run_id, execution_id=execution_id,
                outcome_id=oid, outcome=outcome,
            )
            continue
        count = _count(source.get("actual_frame_count"))
        if count is None:
            result[oid] = _unavailable(
                "invalid_actual_frame_count", run_id=run_id, execution_id=execution_id,
                outcome_id=oid, outcome=outcome,
            )
            continue
        role, trace_path, trace_hash = _outcome_trace_binding(outcome)
        source_path = _resolved_path(source.get("trajectory_path"))
        source_hash = source.get("trajectory_sha256")
        if (not role or source_path is None or trace_path is None or trace_path != source_path
                or str(source.get("trajectory_role") or "") != role
                or not isinstance(source_hash, str) or trace_hash != source_hash):
            result[oid] = _unavailable(
                "outcome_source_mismatch", run_id=run_id, execution_id=execution_id,
                outcome_id=oid, outcome=outcome,
            )
            continue
        verified = []
        for candidate in candidates:
            item = _verified_materialized(candidate, hash_cache)
            if (item is not None and item["role"] == role
                    and Path(item["path"]) == source_path):
                verified.append(item)
        unique = {(item["role"], item["path"], item["sha256"], item["frame_count"])
                  for item in verified}
        if len(unique) != 1:
            result[oid] = _unavailable(
                "ambiguous_source_role_or_path" if unique else "materialized_source_unverified",
                run_id=run_id, execution_id=execution_id, outcome_id=oid, outcome=outcome,
            )
            continue
        materialized = verified[0]
        if materialized["sha256"] != source_hash or materialized["frame_count"] != count:
            result[oid] = _unavailable(
                "mismatched_source_hash", run_id=run_id, execution_id=execution_id,
                outcome_id=oid, outcome=outcome,
            )
            continue
        try:
            fields = {key: source[key] for key in _SOURCE_FIELDS if key in source}
            for key in ("trajectory_path", "derived_source"):
                if isinstance(fields.get(key), Path):
                    fields[key] = str(fields[key])
            copied_source = _json_safe(fields)
            copied_capability = _json_safe(capability) if capability is not None else None
        except ValueError:
            result[oid] = _unavailable(
                "non_json_evidence", run_id=run_id, execution_id=execution_id,
                outcome_id=oid, outcome=outcome,
            )
            continue
        result[oid] = {
            "schema_version": 1, "available": True, "reason": "",
            "run_id": run_id, "execution_id": execution_id, "outcome_id": oid,
            "analysis": str(outcome.get("analysis") or ""),
            "target": str(outcome.get("target") or "system"),
            "pca_diagnostics": None,
            "pca_diagnostics_reason": "awaiting_result_local_validation",
            "trajectory_capability": copied_capability,
            "trajectory_capability_reason": capability_reason,
            "frame_sources": [copied_source],
        }
    for oid in duplicates:
        result[oid]["reason"] = "duplicate_outcome_id"
    return result


def _invalid(reason="invalid_schema"):
    return {"schema_version": 1, "available": False, "reason": reason}


def _nonempty_text(value):
    return isinstance(value, str) and bool(value.strip())


def _absolute_path_text(value):
    return (_nonempty_text(value) and "\0" not in value
            and (PurePosixPath(value).is_absolute() or PureWindowsPath(value).is_absolute()))


def _valid_capability(value):
    if (not isinstance(value, Mapping) or set(value) != _CAPABILITY_FIELDS
            or type(value.get("schema_version")) is not int or value["schema_version"] != 1
            or value.get("stage") != "realized"
            or value.get("reference_mode") not in ("tpr", "first_analyzed_frame")):
        return False
    count = _count(value.get("selected_frame_count"))
    if (count is None or type(value.get("is_single_frame")) is not bool
            or type(value.get("has_temporal_variation")) is not bool
            or value["is_single_frame"] != (count == 1)
            or value["has_temporal_variation"] != (count >= 2)):
        return False
    counts, items = value.get("role_frame_counts"), value.get("capabilities")
    if (not isinstance(counts, Mapping) or not isinstance(items, Mapping)
            or counts.get("aligned") != count
            or any(role not in _CAPABILITY_ROLES or _count(frames) is None
                   for role, frames in counts.items())):
        return False
    for name, item in items.items():
        if (not _nonempty_text(name) or not isinstance(item, Mapping)
                or set(item) != _CAPABILITY_ITEM_FIELDS
                or item.get("status") not in ("AVAILABLE", "SNAPSHOT_ONLY", "NOT_APPLICABLE",
                                               "NOT_APPLICABLE_DEPENDENCY", "BLOCKED_INVALID_INPUT")
                or item.get("temporal_semantics") not in ("TIME_SERIES", "SNAPSHOT", "UNKNOWN")
                or item.get("trajectory_role") not in _CAPABILITY_ROLES
                or _count(item.get("frame_count")) is None
                or item["frame_count"] != counts.get(item["trajectory_role"])
                or (item.get("reason") is not None and not isinstance(item["reason"], str))):
            return False
        expected_semantics = ("TIME_SERIES" if item["status"] == "AVAILABLE" else
                              "SNAPSHOT" if item["status"] == "SNAPSHOT_ONLY" else "UNKNOWN")
        if (item["temporal_semantics"] != expected_semantics
                or (item["status"] == "AVAILABLE" and item["frame_count"] < 2)
                or (item["status"] == "SNAPSHOT_ONLY" and item["frame_count"] != 1)):
            return False
    return True


def normalize_frozen_report_evidence(value: Mapping[str, object]) -> dict[str, object]:
    """Validate and copy one versioned record; unknown fields are rejected."""
    if not isinstance(value, Mapping) or set(value) - _RECORD_FIELDS:
        return _invalid()
    if (type(value.get("schema_version")) is not int or value.get("schema_version") != 1
            or type(value.get("available")) is not bool):
        return _invalid()
    text_fields = ("reason", "run_id", "execution_id", "outcome_id", "analysis", "target",
                   "result_key", "result_status", "pca_diagnostics_reason", "trajectory_capability_reason")
    if any(key in value and not isinstance(value[key], str) for key in text_fields):
        return _invalid()
    if "result_status" in value and value["result_status"] not in {
            "SUCCESS", "WARNING", "SUSPECT", "INVALID", "BLOCKED", "FAILED",
            "NOT_APPLICABLE", "SKIPPED", "LEGACY_UNVERIFIED"}:
        return _invalid()
    if value.get("available") is False:
        copied = _invalid(str(value.get("reason") or "unavailable"))
        for key in ("run_id", "execution_id", "outcome_id", "analysis", "target",
                    "result_key", "result_status"):
            if isinstance(value.get(key), str) and value.get(key):
                copied[key] = value[key]
        return copied
    required = ("run_id", "execution_id", "outcome_id", "analysis", "target")
    if any(not _nonempty_text(value.get(key)) for key in required):
        return _invalid("missing_lineage")
    sources = value.get("frame_sources")
    if not isinstance(sources, (list, tuple)) or len(sources) != 1:
        return _invalid()
    source = sources[0]
    if not isinstance(source, Mapping) or set(source) - _SOURCE_FIELDS:
        return _invalid()
    if (source.get("trajectory_role") not in _SOURCE_ROLES
            or not _absolute_path_text(source.get("trajectory_path"))
            or not isinstance(source.get("trajectory_sha256"), str)
            or re.fullmatch(r"[0-9a-f]{64}", source["trajectory_sha256"]) is None
            or not _nonempty_text(source.get("status"))
            or source.get("sampling_policy") not in ("full_selected_interval", "capped")
            or (source.get("derived_source") is not None
                and not _absolute_path_text(source["derived_source"]))):
        return _invalid()
    if (source.get("outcome_id") != value.get("outcome_id")
            or source.get("analysis") != value.get("analysis")
            or source.get("target") != value.get("target")
            or source.get("actual_reader_status") != "OK"
            or _count(source.get("actual_frame_count")) is None):
        return _invalid("outcome_source_mismatch")
    if value.get("result_key") is not None and (
            not _nonempty_text(value.get("result_key"))
            or source.get("result_key") != value.get("result_key")):
        return _invalid("result_association_mismatch")
    if "result_key" in source and not _nonempty_text(source["result_key"]):
        return _invalid("result_association_mismatch")
    if value.get("pca_diagnostics") is not None and not isinstance(value["pca_diagnostics"], Mapping):
        return _invalid()
    capability = value.get("trajectory_capability")
    if capability is not None and not _valid_capability(capability):
        return _invalid()
    try:
        return _json_safe({key: value[key] for key in _RECORD_FIELDS if key in value})
    except ValueError:
        return _invalid()
