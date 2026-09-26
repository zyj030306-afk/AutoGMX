"""Configuration-aware step checkpointing."""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping


_TOPOLOGY_STAGES = {"topology", "input_topology"}
_SYSTEM_STAGES = {
    "topology_before_solvation", "box", "solvate", "organic_cosolvent_reference",
    "organic_cosolvent", "molecular_ion_solution", "preion_topology", "ions",
    "system", "system_build",
}


def _stage_rank(step: str) -> int | None:
    """Map marker names to the earliest scientific stage they represent."""

    name = str(step).strip().lower()
    if name in _SYSTEM_STAGES:
        return 20
    if name in _TOPOLOGY_STAGES:
        return 10
    if name.startswith("em"):
        return 30
    if name.startswith("heating"):
        return 40
    if name.startswith("nvt"):
        return 50
    if name.startswith("npt"):
        return 60
    if name.startswith(("md", "production")):
        return 70
    if name.startswith(("analysis", "free_energy", "trajectory")):
        return 80
    if name in {"final_report", "report"}:
        return 90
    return None


def fingerprint(data: Mapping[str, Any]) -> str:
    """Return a stable SHA-256 fingerprint for configuration data."""
    payload = json.dumps(data, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def file_fingerprints(paths: Iterable[Path]) -> list[dict[str, Any]]:
    """Hash input files so replacing content at the same path invalidates a marker."""
    result: list[dict[str, Any]] = []
    for item in paths:
        path = Path(item).resolve()
        if not path.is_file():
            result.append({"path": str(path), "missing": True})
            continue
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        result.append({"path": str(path), "size": path.stat().st_size, "sha256": digest.hexdigest()})
    return result


def output_fingerprints(
    paths: Iterable[Path], *, full_hash_limit: int = 64 * 1024 * 1024,
    sample_size: int = 1024 * 1024,
) -> list[dict[str, Any]]:
    """Fingerprint outputs without rereading an entire multi-gigabyte trajectory.

    Small files receive a full SHA-256.  Large trajectories use the first,
    middle and final sample together with size and nanosecond mtime.  This
    catches normal truncation, replacement and accidental edits while keeping
    project resume fast for long simulations.
    """
    result: list[dict[str, Any]] = []
    for item in paths:
        path = Path(item).resolve()
        if not path.is_file():
            result.append({"path": str(path), "missing": True})
            continue
        stat = path.stat()
        digest = hashlib.sha256()
        if stat.st_size <= full_hash_limit:
            with path.open("rb") as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(chunk)
            strategy = "full"
        else:
            offsets = (0, max(0, stat.st_size // 2 - sample_size // 2),
                       max(0, stat.st_size - sample_size))
            with path.open("rb") as handle:
                for offset in offsets:
                    handle.seek(offset)
                    digest.update(offset.to_bytes(8, "little", signed=False))
                    digest.update(handle.read(sample_size))
            strategy = "sampled"
        result.append({
            "path": str(path),
            "size": stat.st_size,
            "mtime_ns": stat.st_mtime_ns,
            "sha256": digest.hexdigest(),
            "strategy": strategy,
        })
    return result


def _same_output_content(
    recorded: object, current: list[dict[str, Any]],
) -> bool:
    """Compare checkpoint outputs by identity and content, not timestamps.

    Copying a complete project or backup software touching an mtime must not
    invalidate an otherwise byte-identical checkpoint.  Paths, sizes, hashes
    and hashing strategies still have to match exactly.
    """
    if not isinstance(recorded, list) or len(recorded) != len(current):
        return False
    keys = ("path", "size", "sha256", "strategy", "missing")
    return all(
        isinstance(old, Mapping)
        and all(old.get(key) == new.get(key) for key in keys)
        for old, new in zip(recorded, current)
    )


def _record_config_hash_migration(
    data: dict[str, Any], previous_hash: object, current_hash: str,
) -> None:
    """Audit a safe cross-version marker migration based on exact stage inputs."""
    raw_metadata = data.get("metadata")
    metadata = dict(raw_metadata) if isinstance(raw_metadata, Mapping) else {}
    raw_migrations = metadata.get("config_hash_migrations")
    migrations = list(raw_migrations) if isinstance(raw_migrations, list) else []
    migrations.append({
        "migrated_at_utc": datetime.now(timezone.utc).isoformat(),
        "previous_config_hash": str(previous_hash or ""),
        "current_config_hash": current_hash,
        "basis": "exact recorded stage-input fingerprints and output-content fingerprints",
    })
    metadata["config_hash_migrations"] = migrations
    data["metadata"] = metadata
    data["config_hash"] = current_hash


def _is_p450_aware_scientific_identity(identity: object) -> bool:
    """Return whether an identity carries configured P450 audit evidence.

    The explicit unconfigured projection emitted for non-P450 projects must
    retain the generic checkpoint reason.  A digest-only payload is accepted
    for compatibility with P450-aware identity records that predate the full
    projection being embedded.
    """

    if not isinstance(identity, Mapping):
        return False
    payload = identity.get("payload")
    if not isinstance(payload, Mapping):
        return False
    projection = payload.get("p450")
    if isinstance(projection, Mapping):
        return projection.get("configured") is not False
    return "p450_identity_digest" in payload


class CheckpointStore:
    """Store completion markers only after all expected files exist."""

    def __init__(self, root: Path, config: Mapping[str, Any]) -> None:
        self.root = Path(root)
        self.directory = self.root / ".checkpoints"
        self.directory.mkdir(parents=True, exist_ok=True)
        self._config = dict(config)
        self.config_hash = fingerprint(config)
        self._identity_overrides: dict[str, Mapping[str, Any] | str] = {}

    def scientific_identity(self, step: str, **kwargs: Any) -> Mapping[str, Any] | None:
        """Return the stage-specific scientific identity for ``step``.

        The import is intentionally lazy: ``workflow.scientific_identity`` uses
        :func:`file_fingerprints` from this module.  Keeping this adapter here
        makes existing callers opt in automatically without creating an import
        cycle, while callers with a more complete identity (for example after
        a topology build) may pass it explicitly to ``complete``.
        """
        if not kwargs and step in self._identity_overrides:
            cached = self._identity_overrides[step]
            return cached if isinstance(cached, Mapping) else None

        from .scientific_identity import scientific_identity_for_stage

        return scientific_identity_for_stage(self._config, step, **kwargs)

    def marker(self, step: str) -> Path:
        return self.directory / f"{step}.json"

    def _config_for_identity(self) -> Mapping[str, Any]:
        return self._config

    def invalidate_downstream(
        self,
        step: str,
        *,
        reason: str,
        comparison: str = "SCIENTIFIC_DIFFERENCE",
        expected_identity: Mapping[str, Any] | None = None,
        recorded_identity: object = None,
    ) -> list[Path]:
        """Deactivate ``step`` and all downstream completion markers.

        Markers are moved, never deleted.  One archive directory and manifest
        preserve the exact prior records, making invalidation auditable while
        ensuring no stale active completion marker can be adopted later.
        """

        origin_rank = _stage_rank(step)
        candidates: list[Path] = []
        for marker in sorted(self.directory.glob("*.json")):
            rank = _stage_rank(marker.stem)
            if (
                (origin_rank is not None and rank is not None and rank >= origin_rank)
                or (origin_rank is None and marker.stem == str(step))
            ):
                candidates.append(marker)
        if not candidates:
            return []
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
        archive = self.directory / "invalidated" / f"{stamp}-{uuid.uuid4().hex[:8]}"
        archive.mkdir(parents=True, exist_ok=False)
        moved: list[Path] = []
        for marker in candidates:
            destination = archive / marker.name
            os.replace(marker, destination)
            moved.append(destination)
        audit = {
            "invalidated_at_utc": datetime.now(timezone.utc).isoformat(),
            "trigger_step": str(step),
            "reason": str(reason),
            "comparison": str(comparison),
            "expected_scientific_identity": dict(expected_identity or {}),
            "recorded_scientific_identity": recorded_identity,
            "markers": [path.name for path in moved],
        }
        self._write_marker(archive / "invalidation.json", audit)
        return moved

    def is_complete(
        self, step: str, outputs: Iterable[Path], *, inputs: Iterable[Path] | None = None,
        scientific_identity: Mapping[str, Any] | str | None = None,
    ) -> bool:
        paths = [Path(path) for path in outputs]
        marker = self.marker(step)
        if not marker.is_file():
            return False
        try:
            data = json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return False
        current_inputs = file_fingerprints(inputs) if inputs is not None else None
        recorded_inputs = data.get("inputs")
        if current_inputs is not None and recorded_inputs != current_inputs:
            return False
        expected_identity = scientific_identity
        if expected_identity is None:
            expected_identity = self.scientific_identity(step)
        if expected_identity is not None:
            recorded_identity = data.get("scientific_identity")
            if isinstance(expected_identity, Mapping):
                from .scientific_identity import (
                    IDENTITY_MATCH,
                    compare_scientific_identities,
                )

                comparison = compare_scientific_identities(
                    expected_identity, recorded_identity,
                )
                # UNKNOWN and UNRESOLVED_DIFFERENCE are deliberately treated
                # like scientific mismatches.  Old or malformed markers are
                # archived with every downstream marker before returning.
                if comparison != IDENTITY_MATCH:
                    reason = (
                        "P450_SCIENTIFIC_DIFFERENCE"
                        if (
                            _is_p450_aware_scientific_identity(expected_identity)
                            and _is_p450_aware_scientific_identity(recorded_identity)
                        )
                        else (
                            "checkpoint scientific identity did not match the current "
                            "canonical stage inputs"
                        )
                    )
                    self.invalidate_downstream(
                        step,
                        reason=reason,
                        comparison=comparison,
                        expected_identity=expected_identity,
                        recorded_identity=recorded_identity,
                    )
                    return False
            elif str(recorded_identity or "") != str(expected_identity):
                self.invalidate_downstream(
                    step,
                    reason="legacy scientific identity string changed",
                    expected_identity=None,
                    recorded_identity=recorded_identity,
                )
                return False
        previous_config_hash = data.get("config_hash")
        migrate_config_hash = previous_config_hash != self.config_hash
        if migrate_config_hash and (current_inputs is None or recorded_inputs is None):
            # A global configuration change is safe to migrate only when the
            # marker recorded the exact stage-specific inputs requested now.
            return False
        recorded_paths = [
            str(Path(path).expanduser().resolve()) for path in data.get("outputs", [])
        ]
        requested_paths = [str(path.expanduser().resolve()) for path in paths]
        if recorded_paths != requested_paths:
            return False
        current_outputs = output_fingerprints(paths)
        if any(item.get("missing") or int(item.get("size", 0)) <= 0 for item in current_outputs):
            return False
        recorded_outputs = data.get("output_fingerprints")
        if recorded_outputs is None:
            # Upgrade valid pre-fingerprint markers in place so existing projects
            # remain resumable; all subsequent edits are then detected.
            data["outputs"] = requested_paths
            data["output_fingerprints"] = current_outputs
            if migrate_config_hash:
                _record_config_hash_migration(data, previous_config_hash, self.config_hash)
            self._write_marker(marker, data)
            return True
        if recorded_outputs == current_outputs:
            if migrate_config_hash:
                _record_config_hash_migration(data, previous_config_hash, self.config_hash)
                self._write_marker(marker, data)
            return True
        if _same_output_content(recorded_outputs, current_outputs):
            # Refresh only metadata that changed while preserving the original
            # step/config/input evidence.  Content changes are never adopted.
            data["output_fingerprints"] = current_outputs
            if migrate_config_hash:
                _record_config_hash_migration(data, previous_config_hash, self.config_hash)
            self._write_marker(marker, data)
            return True
        return False

    def complete(
        self,
        step: str,
        outputs: Iterable[Path],
        metadata: Mapping[str, Any] | None = None,
        *,
        inputs: Iterable[Path] | None = None,
        scientific_identity: Mapping[str, Any] | str | None = None,
    ) -> None:
        paths = [Path(path) for path in outputs]
        missing = [str(path) for path in paths if not path.is_file() or path.stat().st_size == 0]
        if missing:
            raise FileNotFoundError("Cannot checkpoint missing/empty output(s): " + ", ".join(missing))
        data = {
            "step": step,
            "completed_at_utc": datetime.now(timezone.utc).isoformat(),
            "config_hash": self.config_hash,
            "outputs": [str(path.expanduser().resolve()) for path in paths],
            "output_fingerprints": output_fingerprints(paths),
            "metadata": dict(metadata or {}),
        }
        identity = scientific_identity
        if identity is None:
            identity = self.scientific_identity(step)
        if identity is not None:
            data["scientific_identity"] = (
                dict(identity) if isinstance(identity, Mapping) else str(identity)
            )
            self._identity_overrides[step] = identity
        if inputs is not None:
            data["inputs"] = file_fingerprints(inputs)
        self._write_marker(self.marker(step), data)

    def adopt_existing(
        self,
        step: str,
        outputs: Iterable[Path],
        *,
        validated_by: str,
        inputs: Iterable[Path] | None = None,
        evidence: Mapping[str, Any] | None = None,
        scientific_identity: Mapping[str, Any] | str | None = None,
    ) -> None:
        """Checkpoint existing outputs after a caller performs a named validation.

        This deliberately does not provide an ``exists == complete`` shortcut.
        Recovery callers must name the validation they performed; ``complete``
        still verifies every adopted output is present and non-empty and records
        fresh content fingerprints for future resumes.
        """
        validation = str(validated_by).strip()
        if not validation:
            raise ValueError("validated_by is required when adopting existing outputs")
        metadata: dict[str, Any] = {
            "recovered_from_existing_outputs": True,
            "validated_by": validation,
        }
        if evidence:
            metadata["evidence"] = dict(evidence)
        self.complete(
            step, outputs, metadata, inputs=inputs,
            scientific_identity=scientific_identity,
        )

    @staticmethod
    def _write_marker(marker: Path, data: Mapping[str, Any]) -> None:
        temporary = marker.with_suffix(marker.suffix + ".tmp")
        try:
            # Flush metadata before the atomic rename.  This protects parent
            # process crashes from leaving a truncated checkpoint marker while
            # keeping the scientific outputs themselves untouched.
            with temporary.open("w", encoding="utf-8", newline="") as handle:
                handle.write(json.dumps(data, indent=2, ensure_ascii=False))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, marker)
        finally:
            temporary.unlink(missing_ok=True)

    def status(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for marker in sorted(self.directory.glob("*.json")):
            try:
                result.append(json.loads(marker.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                result.append({"step": marker.stem, "invalid_marker": True})
        return result
