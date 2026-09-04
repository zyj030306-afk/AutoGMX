"""Configuration-aware step checkpointing."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping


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


class CheckpointStore:
    """Store completion markers only after all expected files exist."""

    def __init__(self, root: Path, config: Mapping[str, Any]) -> None:
        self.root = Path(root)
        self.directory = self.root / ".checkpoints"
        self.directory.mkdir(parents=True, exist_ok=True)
        self.config_hash = fingerprint(config)

    def marker(self, step: str) -> Path:
        return self.directory / f"{step}.json"

    def is_complete(
        self, step: str, outputs: Iterable[Path], *, inputs: Iterable[Path] | None = None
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
        self.complete(step, outputs, metadata, inputs=inputs)

    @staticmethod
    def _write_marker(marker: Path, data: Mapping[str, Any]) -> None:
        temporary = marker.with_suffix(marker.suffix + ".tmp")
        temporary.write_text(
            json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8",
        )
        os.replace(temporary, marker)

    def status(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for marker in sorted(self.directory.glob("*.json")):
            try:
                result.append(json.loads(marker.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                result.append({"step": marker.stem, "invalid_marker": True})
        return result
