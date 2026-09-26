"""RMSD reference identity and reuse gating.

Reference identity is a cache-correctness key, not decoration: a reference may
only be reused when the identity recomputed from the *current* inputs equals the
identity recorded alongside the cached artifact. The identity binds content
hashes, so a changed trajectory file invalidates a reused reference even when
the configuration string is unchanged.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from workflow.errors import ValidationError

REFERENCE_IDENTITY_SCHEMA = 1


def _sha256_file(path: Path) -> str | None:
    try:
        digest = hashlib.sha256()
        with Path(path).open("rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(block)
        return digest.hexdigest()
    except OSError:
        return None


def effective_trajectory_identity(
    trajectory: Path,
    *,
    requested_start_ps: float | None,
    requested_end_ps: float | None,
    frame_stride: int,
    pbc_policy: str,
    fit_policy: str,
    trajectory_sha256: str | None = None,
) -> dict[str, Any]:
    """Return the content-bound identity payload for an effective trajectory."""
    trajectory = Path(trajectory)
    digest = trajectory_sha256 or _sha256_file(trajectory)
    if not isinstance(digest, str) or len(digest) != 64:
        raise ValidationError(
            "RMSD_REFERENCE_GENERATION_FAILED: effective trajectory is unreadable"
        )
    return {
        "schema_version": REFERENCE_IDENTITY_SCHEMA,
        "effective_trajectory_sha256": digest,
        "requested_start_ps": None if requested_start_ps is None else float(requested_start_ps),
        "requested_end_ps": None if requested_end_ps is None else float(requested_end_ps),
        "frame_stride": int(frame_stride),
        "pbc_policy": str(pbc_policy),
        "fit_policy": str(fit_policy),
    }


def reference_identity(
    trajectory_identity: Mapping[str, Any],
    *,
    first_frame_sha256: str,
    actual_first_time_ps: float,
    actual_last_time_ps: float,
    frame_count: int,
    atom_count: int,
    serialization: str,
    fit_group: str | None = None,
    measurement_group: str | None = None,
) -> str:
    """Hash the effective-trajectory identity plus the captured frame[0] facts."""
    payload = {
        **dict(trajectory_identity),
        "first_frame_sha256": str(first_frame_sha256),
        "actual_first_frame_time_ps": float(actual_first_time_ps),
        "actual_last_frame_time_ps": float(actual_last_time_ps),
        "frame_count": int(frame_count),
        "atom_count": int(atom_count),
        "reference_serialization_version": str(serialization),
        "fit_selection": fit_group,
        "measurement_selection": measurement_group,
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def load_cached_reference(path: Path) -> dict[str, Any] | None:
    """Return a previously written reference manifest, or None when unusable."""
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    return payload if isinstance(payload, dict) else None


def reusable_reference(
    cached: Mapping[str, Any] | None, *, expected_identity: str,
    reference_path: Path | None = None,
) -> bool:
    """Return whether a cached reference may be reused for this exact request.

    Reuse requires all of: a recorded identity, an exact identity match, and a
    reference artifact whose bytes still hash to the recorded value.
    """
    if not isinstance(cached, Mapping):
        return False
    if cached.get("reference_identity") != expected_identity:
        return False
    recorded_hash = cached.get("reference_sha256")
    if not isinstance(recorded_hash, str) or len(recorded_hash) != 64:
        return False
    target = reference_path or cached.get("reference_artifact")
    if not target:
        return False
    return _sha256_file(Path(str(target))) == recorded_hash


def tpr_reference_identity(
    tpr: Path,
    *,
    fit_group: str | None,
    measurement_group: str | None,
    fit_atom_count: int | None = None,
    measurement_atom_count: int | None = None,
) -> dict[str, Any]:
    """Identity of the reference coordinates embedded in a TPR.

    The TPR content hash is the scientific identity; the file path is not.
    A TPR whose bytes cannot be read yields an explicit unknown identity rather
    than a fabricated one.
    """
    tpr = Path(tpr)
    digest = _sha256_file(tpr)
    return {
        "reference_mode": "tpr",
        "reference_structure_identity": (
            f"tpr-sha256:{digest}" if digest else "tpr-reference-identity-unknown"
        ),
        "tpr_sha256": digest,
        "fit_selection_name": fit_group,
        "measurement_selection_name": measurement_group,
        "fit_selection_atom_count": fit_atom_count,
        "measurement_selection_atom_count": measurement_atom_count,
    }


def tpr_policy_from_provenance(provenance: Mapping[str, Any]) -> str | None:
    """Return ``tpr_reference_identity_unknown`` when a TPR hash was never recorded."""
    if str(provenance.get("reference_mode") or "").strip().lower() != "tpr":
        return None
    parameters = provenance.get("parameters")
    parameters = parameters if isinstance(parameters, Mapping) else {}
    for source in (provenance, parameters):
        digest = source.get("tpr_sha256")
        if isinstance(digest, str) and len(digest) == 64:
            return None
    return "tpr_reference_identity_unknown"
