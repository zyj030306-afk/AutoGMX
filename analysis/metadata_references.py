"""Small, integrity-checked references for repeated scientific metadata.

Large evidence objects are stored once in a canonical location.  Consumers
may expand a reference only after validating its JSON pointer and digest.  A
bad pointer, digest, source tag, or recursive reference is an error rather
than a best-effort fallback, because silently dropping provenance changes the
scientific identity of a result.
"""

from __future__ import annotations

from collections.abc import Mapping
import hashlib
from typing import Any

from .provenance import _canonical_shape, digest_json, iter_canonical_json


REFERENCE_SCHEMA_VERSION = 1
REFERENCE_TAG = "$ref"


class MetadataReferenceError(ValueError):
    """Raised when a metadata reference cannot be trusted or expanded."""


def metadata_reference(
    pointer: str, value: Any, *, scope: str = "global",
) -> dict[str, str | int]:
    """Create a compact, stable reference to *value* at a JSON pointer."""

    if not isinstance(pointer, str) or not pointer.startswith("#/"):
        raise MetadataReferenceError("metadata reference pointer must start with #/")
    digest = digest_json(value)
    if scope not in {"global", "local"}:
        raise MetadataReferenceError("metadata reference scope is invalid")
    return {
        "schema_version": REFERENCE_SCHEMA_VERSION,
        REFERENCE_TAG: pointer,
        "source": pointer,
        "scope": scope,
        "sha256": digest,
    }


def is_metadata_reference(value: Any) -> bool:
    return isinstance(value, Mapping) and REFERENCE_TAG in value


def _pointer_target_with_path(root: Any, pointer: str) -> tuple[Any, tuple[str, ...]]:
    if not isinstance(pointer, str) or not pointer.startswith("#/"):
        raise MetadataReferenceError("metadata reference has an invalid pointer")
    current = root
    path = []
    for raw_part in pointer[2:].split("/"):
        part = raw_part.replace("~1", "/").replace("~0", "~")
        if isinstance(current, Mapping):
            if part not in current:
                raise MetadataReferenceError(f"metadata reference target is missing: {pointer}")
            current = current[part]
            path.append(part)
        elif isinstance(current, (list, tuple)) and part.isdigit():
            index = int(part)
            if index >= len(current):
                raise MetadataReferenceError(f"metadata reference target is missing: {pointer}")
            current = current[index]
            path.append(str(index))
        else:
            raise MetadataReferenceError(f"metadata reference source is invalid: {pointer}")
    return current, tuple(path)


def _pointer_target(root: Any, pointer: str) -> Any:
    return _pointer_target_with_path(root, pointer)[0]


def resolve_metadata_references(value: Any, root: Any | None = None, *, _stack: tuple = (),
                                _local_root: Any | None = None) -> Any:
    """Return a recursively expanded copy, failing closed on bad references."""

    root = value if root is None else root

    def resolve(current: Any, local_root: Any, stack: tuple) -> Any:
        if is_metadata_reference(current):
            pointer = current.get(REFERENCE_TAG)
            source = current.get("source")
            schema = current.get("schema_version")
            scope = current.get("scope", "global")
            expected = current.get("sha256")
            if schema != REFERENCE_SCHEMA_VERSION:
                raise MetadataReferenceError("unsupported metadata reference schema")
            if scope not in {"global", "local"}:
                raise MetadataReferenceError("metadata reference scope is invalid")
            if not isinstance(pointer, str) or source != pointer:
                raise MetadataReferenceError("metadata reference source does not match pointer")
            if not isinstance(expected, str) or len(expected) != 64 or expected.lower() != expected:
                raise MetadataReferenceError("metadata reference digest is invalid")
            target_root = local_root if scope == "local" else root
            token = (id(target_root), pointer)
            if token in stack or pointer in stack:
                raise MetadataReferenceError("metadata reference cycle detected")
            target = _pointer_target(target_root, pointer)
            if digest_json(target) != expected:
                raise MetadataReferenceError("metadata reference digest mismatch")
            # Local namespace and global document ownership are separate. A
            # local hop must not change the meaning of a nested global hop.
            return resolve(target, target, (*stack, token))
        if isinstance(current, Mapping):
            namespace = current if "canonical_evidence" in current else local_root
            return {
                str(key): resolve(item, namespace, stack)
                for key, item in current.items()
            }
        if isinstance(current, (list, tuple)):
            return [resolve(item, local_root, stack) for item in current]
        return current

    return resolve(value, _local_root if _local_root is not None else
                   value if isinstance(value, Mapping) else root, _stack)


def compact_repeated_metadata(
    payload: Mapping[str, Any], *, keys: tuple[str, ...] = (
        "ligand_image_definition", "trajectory_roles", "spatial_analysis",
        "sasa_spatial_definition", "metric_definitions",
    ),
    min_bytes: int = 8192,
) -> dict[str, Any]:
    """Replace repeated large metadata mappings with global JSON references.

    The first occurrence remains canonical.  Only exact repeated values under
    explicitly named scientific-definition keys are compacted, so numerical
    arrays and unrelated user metadata are never altered.
    """

    if min_bytes < 0:
        raise ValueError("min_bytes must be non-negative")
    # Validate all values, including non-candidates, without encoding or copy.
    _canonical_shape(payload)
    root = payload
    allowed = frozenset(keys) & {
        "ligand_image_definition", "trajectory_roles", "spatial_analysis",
        "sasa_spatial_definition", "metric_definitions",
    }
    occurrences: dict[str, list[tuple[str, ...]]] = {}
    values: dict[tuple[str, ...], Any] = {}
    sizes: dict[tuple[str, ...], int] = {}
    candidate_cache: dict[int, tuple[Any, str, int]] = {}
    protected: list[tuple[str, ...]] = []

    def contains_reference(value: Any) -> bool:
        if is_metadata_reference(value):
            return True
        if isinstance(value, Mapping):
            return any(contains_reference(item) for item in value.values())
        if isinstance(value, (list, tuple)):
            return any(contains_reference(item) for item in value)
        return False

    def walk(value: Any, path: tuple[str, ...], local_root: Any, local_path: tuple[str, ...]) -> None:
        if is_metadata_reference(value):
            # Validate before any rewrite and protect the target's complete
            # bytes, including all ancestors and descendants affected by it.
            resolve_metadata_references(value, root, _local_root=local_root)
            target_root = local_root if value.get("scope") == "local" else root
            _, target_path = _pointer_target_with_path(target_root, value[REFERENCE_TAG])
            protected.append((local_path if value.get("scope") == "local" else ()) + target_path)
            return
        if isinstance(value, Mapping):
            if "canonical_evidence" in value:
                local_root, local_path = value, path
            for key, item in value.items():
                child = path + (key,)
                if key in allowed and isinstance(item, Mapping) and not contains_reference(item):
                    cached = candidate_cache.get(id(item))
                    if cached is not None and cached[0] is item:
                        digest, encoded_size = cached[1:]
                    else:
                        hasher = hashlib.sha256()
                        encoded_size = 0
                        for chunk in iter_canonical_json(item):
                            encoded = chunk.encode("utf-8")
                            hasher.update(encoded)
                            encoded_size += len(encoded)
                        digest = hasher.hexdigest()
                        candidate_cache[id(item)] = (item, digest, encoded_size)
                    if encoded_size >= min_bytes:
                        occurrences.setdefault(digest, []).append(child)
                        values[child] = item
                        sizes[child] = encoded_size
                if isinstance(item, (Mapping, list, tuple)):
                    walk(item, child, local_root, local_path)
        elif isinstance(value, (list, tuple)):
            for index, item in enumerate(value):
                if isinstance(item, (Mapping, list, tuple)):
                    walk(item, path + (str(index),), local_root, local_path)

    walk(root, (), root, ())
    replacements: dict[tuple[str, ...], dict[str, Any]] = {}

    def overlaps(path: tuple[str, ...]) -> bool:
        return any(path[:len(owner)] == owner or owner[:len(path)] == path
                   for owner in protected)

    # An accepted parent owns its whole subtree. A descendant cannot rewrite
    # its canonical bytes, and an ancestor cannot later remove its target.
    groups = sorted(occurrences.items(), key=lambda group: (min(map(len, group[1])), group[1][0]))
    for digest, paths in groups:
        available = [path for path in paths if not overlaps(path)]
        while len(available) >= 2:
            canonical = available[0]
            exact = [path for path in available[1:]
                     if sizes[path] == sizes[canonical] and values[path] == values[canonical]]
            if exact:
                pointer = "#/" + "/".join(
                    part.replace("~", "~0").replace("/", "~1") for part in canonical
                )
                reference = {
                    "schema_version": REFERENCE_SCHEMA_VERSION,
                    REFERENCE_TAG: pointer,
                    "source": pointer,
                    "scope": "global",
                    "sha256": digest,
                }
                for duplicate in exact:
                    replacements[duplicate] = reference.copy()
                protected.extend((canonical, *exact))
                available = [path for path in available if path not in {canonical, *exact}
                             and not overlaps(path)]
            else:
                available.pop(0)

    if not replacements:
        return dict(payload)

    def rebuild(value: Any, path: tuple[str, ...]) -> Any:
        if path in replacements:
            return replacements[path]
        if isinstance(value, Mapping):
            return {str(key): rebuild(item, path + (str(key),)) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [rebuild(item, path + (str(index),)) for index, item in enumerate(value)]
        return value

    return rebuild(root, ())


def resolve_result_details(details: Mapping[str, Any]) -> dict[str, Any]:
    """Resolve a result's local ``figure_analysis`` reference namespace.

    The canonical figure analysis lives at ``#/figure_analysis``.  This
    helper is intentionally strict so trusted readers do not silently consume
    a missing or redirected per-source analysis.
    """

    raw = dict(details)
    canonical_raw = raw.get("figure_analysis")
    if canonical_raw is not None:
        if not isinstance(canonical_raw, Mapping):
            raise MetadataReferenceError("canonical figure_analysis is not an object")
        canonical = resolve_metadata_references(canonical_raw, canonical_raw)
        raw["figure_analysis"] = canonical
    source_map = raw.get("figure_analyses_by_source")
    if source_map is not None:
        if not isinstance(source_map, Mapping):
            raise MetadataReferenceError("figure_analyses_by_source is not an object")
        resolved_sources: dict[str, Any] = {}
        # References in this map use the result-details namespace, while
        # nested references inside the canonical analysis use that analysis as
        # their own namespace.
        details_namespace = dict(details)
        for source, item in source_map.items():
            target = resolve_metadata_references(item, details_namespace)
            if not isinstance(target, Mapping):
                raise MetadataReferenceError("referenced figure analysis is not an object")
            resolved_sources[str(source)] = resolve_metadata_references(target, target)
        raw["figure_analyses_by_source"] = resolved_sources
    return raw

