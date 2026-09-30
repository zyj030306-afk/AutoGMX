"""Periodic-boundary correction and fitting."""

from __future__ import annotations

import math
import hashlib
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from workflow.runner import CommandRunner
from workflow.errors import ValidationError
from workflow.file_identity import exact_sha256
from .scientific_identity import SASA_IMAGE_POLICY_ID


def capture_effective_first_frame(
    trajectory: Path, output_dir: Path, *, requested_start_ps=None,
    requested_end_ps=None, frame_stride=1, pbc_policy="", fit_policy="",
    aligned_evidence: Mapping[str, Any] | None = None,
) -> Path:
    """Persist frame[0] evidence from the final, already selected trajectory.

    Coordinates are stored losslessly relative to the reader's float32 values
    in Angstrom. This NPZ is not substituted for a GROMACS -s topology.
    No time selection, nearest-time search or time-axis reset is performed.
    """
    import numpy as np
    import MDAnalysis as mda

    trajectory = Path(trajectory).resolve()
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    from .rmsd_identity import (
        effective_trajectory_identity, load_cached_reference, reference_identity,
        reusable_reference,
    )
    manifest = output_dir / "effective_trajectory_reference.json"
    before = trajectory.stat()
    verified_evidence = (
        aligned_evidence
        if isinstance(aligned_evidence, Mapping)
        and str(aligned_evidence.get("role")) == "aligned"
        and Path(str(aligned_evidence.get("path"))).resolve() == trajectory
        and aligned_evidence.get("sha256")
        and aligned_evidence.get("frame_count") is not None
        and len(aligned_evidence.get("actual_timestamps_ps") or ()) == int(aligned_evidence["frame_count"])
        else None
    )
    trajectory_sha256 = exact_sha256(trajectory)
    if verified_evidence is not None and trajectory_sha256 != verified_evidence["sha256"]:
        verified_evidence = None
    trajectory_identity = effective_trajectory_identity(
        trajectory, requested_start_ps=requested_start_ps,
        requested_end_ps=requested_end_ps, frame_stride=frame_stride,
        pbc_policy=pbc_policy, fit_policy=fit_policy,
        trajectory_sha256=trajectory_sha256,
    )
    # Cache hard gate: a reference is reused only when the identity recomputed
    # from the current inputs matches the recorded one *and* the stored artifact
    # still hashes to its recorded value. A changed window, sampling, PBC or fit
    # policy, or changed trajectory content, therefore forces regeneration.
    cached = load_cached_reference(manifest)
    if isinstance(cached, Mapping):
        expected = reference_identity(
            trajectory_identity,
            first_frame_sha256=str(cached.get("first_frame_sha256") or ""),
            actual_first_time_ps=float(cached.get("actual_first_frame_time_ps") or 0.0),
            actual_last_time_ps=float(cached.get("actual_last_frame_time_ps") or 0.0),
            frame_count=int(cached.get("frame_count") or 0),
            atom_count=int(cached.get("atom_count") or 0),
            serialization=str(cached.get("serialization") or ""),
            fit_group=cached.get("fit_selection"),
            measurement_group=cached.get("measurement_selection"),
        )
        if reusable_reference(cached, expected_identity=expected):
            return manifest
    reader = mda.coordinates.core.reader(str(trajectory))
    try:
        count = len(reader)
        if count < 1:
            raise ValidationError("RMSD_REFERENCE_GENERATION_FAILED: effective trajectory is empty")
        first = reader[0]
        first_time = float(first.time)
        positions = np.asarray(first.positions, dtype=np.float32).copy()
        box = None if first.dimensions is None else np.asarray(first.dimensions).copy()
        if verified_evidence is not None and int(verified_evidence["frame_count"]) == count:
            recorded_times = verified_evidence["actual_timestamps_ps"]
            if float(recorded_times[0]) == first_time:
                last_time = float(recorded_times[-1])
            else:
                last_time = float(reader[count - 1].time)
        else:
            last_time = float(reader[count - 1].time)
    finally:
        reader.close()
    if not np.isfinite(positions).all() or not math.isfinite(first_time) or not math.isfinite(last_time):
        raise ValidationError("RMSD_REFERENCE_GENERATION_FAILED: nonfinite frame data")
    after = trajectory.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValidationError("RMSD_REFERENCE_IDENTITY_MISMATCH: trajectory changed during reference capture")
    identity = dict(
        trajectory_sha256=trajectory_sha256, requested_start_ps=requested_start_ps,
        requested_end_ps=requested_end_ps, frame_stride=frame_stride,
        pbc_policy=pbc_policy, fit_policy=fit_policy,
        serialization="numpy-float32-angstrom-v1")
    identity_hash = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    reference = output_dir / f"rmsd-frame-zero-{identity_hash}.npz"
    with tempfile.NamedTemporaryFile(dir=output_dir, suffix=".npz", delete=False) as stream:
        temporary = Path(stream.name)
        np.savez(stream, positions=positions, time_ps=np.array(first_time),
                 dimensions=np.array([]) if box is None else box)
    # Round-trip the artifact; not a substitute for a GROMACS RMSD baseline.
    with np.load(temporary, allow_pickle=False) as restored:
        if not np.array_equal(restored["positions"], positions) or float(restored["time_ps"]) != first_time:
            raise ValidationError("RMSD_REFERENCE_IDENTITY_MISMATCH: coordinate serialization changed")
    os.replace(temporary, reference)
    artifact_sha256 = hashlib.sha256(reference.read_bytes()).hexdigest()
    first_frame_sha256 = hashlib.sha256(
        np.asarray(positions, dtype=np.float32).tobytes()).hexdigest()
    computed_identity = reference_identity(
        trajectory_identity, first_frame_sha256=first_frame_sha256,
        actual_first_time_ps=first_time, actual_last_time_ps=last_time,
        frame_count=count, atom_count=int(positions.shape[0]),
        serialization="numpy-float32-angstrom-v1",
    )
    metadata = {
        **identity, "frame_sequence_identity": identity_hash,
        **trajectory_identity,
        "reference_identity": computed_identity,
        "reference_identity_schema": 1,
        "first_frame_sha256": first_frame_sha256,
        "effective_trajectory": str(trajectory), "frame_count": count,
        "actual_first_frame_time_ps": first_time, "actual_last_frame_time_ps": last_time,
        "reference_frame_index": 0, "atom_count": int(positions.shape[0]),
        "reference_artifact": str(reference.resolve()),
        "reference_sha256": artifact_sha256,
        "coordinate_unit": "angstrom", "time_unit": "ps",
        "reference_scope": "dataset_local", "coordinate_roundtrip_exact": True,
        "gromacs_same_frame_baseline": None, "acceptance_tolerance_nm": None,
        "rmsd_execution_switched": False,
    }
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=output_dir, delete=False) as stream:
        json.dump(metadata, stream, indent=2, ensure_ascii=False)
        temporary_manifest = Path(stream.name)
    os.replace(temporary_manifest, manifest)
    return manifest


MONOMER_PBC_PIPELINE = (
    "whole -> effective-first-frame nojump -> mol-center -> rot+trans fit"
)
MULTIMER_PBC_PIPELINE = (
    "whole -> cluster(Multimer_Aggregate) -> mol-center -> rot+trans fit"
)


@dataclass(frozen=True)
class MonomerTrajectoryPolicy:
    """Scientific ownership of the monomer PBC/fit pipeline."""

    name: str = "monomer"
    continuity: str = "nojump_before_center"
    reconstruction_sampling: str = "full_selected_interval"
    center_policy: str = "mol-center-compact"
    fit_policy: str = "rot+trans"

    @property
    def pipeline(self) -> str:
        return MONOMER_PBC_PIPELINE


@dataclass(frozen=True)
class MultimerTrajectoryPolicy:
    """Independent aggregate policy; no monomer nojump is assumed."""

    name: str = "multimer"
    continuity: str = "whole_then_aggregate_cluster"
    reconstruction_sampling: str = "full_selected_interval"
    center_policy: str = "aggregate-mol-center-compact"
    fit_policy: str = "rot+trans"

    @property
    def pipeline(self) -> str:
        return MULTIMER_PBC_PIPELINE


@dataclass(frozen=True)
class ActualSamplingEvidence:
    """Observed time-axis evidence from a materialized trajectory/XVG."""

    frame_count: int
    first_time_ps: float | None
    last_time_ps: float | None
    timestamps_ps: tuple[float, ...]
    effective_stride: float | None
    monotonicity: str
    duplicate_timestamps: tuple[float, ...] = ()
    unexpected_gaps_ps: tuple[float, ...] = ()
    status: str = "OK"

    def as_dict(self, *, include_timestamps: bool = True) -> dict[str, Any]:
        payload = {
            "frame_count": int(self.frame_count),
            "actual_first_timestamp_ps": self.first_time_ps,
            "actual_last_timestamp_ps": self.last_time_ps,
            "effective_stride": self.effective_stride,
            "monotonicity": self.monotonicity,
            "duplicate_timestamps_ps": list(self.duplicate_timestamps),
            "unexpected_gaps_ps": list(self.unexpected_gaps_ps),
            "time_axis_status": self.status,
        }
        if include_timestamps:
            payload["actual_timestamps_ps"] = list(self.timestamps_ps)
        return payload


def sampling_evidence_from_timestamps(
    timestamps: Sequence[float],
    *,
    expected_dt_ps: float | None = None,
    expected_stride: int | None = None,
    gap_tolerance: float = 0.05,
) -> ActualSamplingEvidence:
    """Validate an ordered timestamp sequence without repairing it.

    The returned evidence is deliberately descriptive.  It never sorts,
    de-duplicates, interpolates, or drops frames; callers must route a bad
    status into the existing trust gate instead of continuing as if the axis
    were valid.
    """
    import math

    values = tuple(float(item) for item in timestamps)
    finite = all(math.isfinite(item) for item in values)
    differences = tuple(
        values[index + 1] - values[index] for index in range(max(0, len(values) - 1))
    )
    duplicates = tuple(values[index] for index, delta in enumerate(differences) if delta == 0)
    reset = any(delta < 0 for delta in differences)
    monotonicity = "strictly_increasing" if finite and all(delta > 0 for delta in differences) else (
        "non_monotonic" if reset else "duplicate_or_flat"
    )
    positive = tuple(delta for delta in differences if delta > 0 and math.isfinite(delta))
    median_dt = None
    if positive:
        ordered = sorted(positive)
        median_dt = ordered[len(ordered) // 2] if len(ordered) % 2 else (
            ordered[len(ordered) // 2 - 1] + ordered[len(ordered) // 2]
        ) / 2.0
    expected = None
    if expected_dt_ps is not None and math.isfinite(float(expected_dt_ps)) and float(expected_dt_ps) > 0:
        expected = float(expected_dt_ps) * max(1, int(expected_stride or 1))
    elif median_dt is not None:
        expected = median_dt
    gaps = tuple(
        delta for delta in differences
        if delta > 0 and expected is not None and abs(delta - expected) > abs(expected) * float(gap_tolerance)
    )
    status = "OK"
    if not finite:
        status = "NONFINITE_TIME_AXIS"
    elif reset:
        status = "TIME_RESET"
    elif duplicates:
        status = "DUPLICATE_TIMESTAMP"
    elif gaps:
        status = "UNEXPECTED_TIME_GAP"
    return ActualSamplingEvidence(
        frame_count=len(values),
        first_time_ps=values[0] if values else None,
        last_time_ps=values[-1] if values else None,
        timestamps_ps=values,
        effective_stride=(
            None if expected_dt_ps is None or median_dt is None
            else median_dt / float(expected_dt_ps)
        ),
        monotonicity=monotonicity,
        duplicate_timestamps=duplicates,
        unexpected_gaps_ps=gaps,
        status=status,
    )


def read_actual_sampling_evidence(
    trajectory: Path,
    *,
    expected_dt_ps: float | None = None,
    expected_stride: int | None = None,
) -> ActualSamplingEvidence:
    """Read timestamps from a materialized trajectory using MDAnalysis."""
    import MDAnalysis as mda

    reader = mda.coordinates.core.reader(str(Path(trajectory)))
    try:
        timestamps = [float(reader[index].time) for index in range(len(reader))]
    finally:
        reader.close()
    return sampling_evidence_from_timestamps(
        timestamps, expected_dt_ps=expected_dt_ps, expected_stride=expected_stride,
    )


def actual_sampling_from_role_evidence(
    trajectory: Path,
    role_evidence: Mapping[str, Any] | None,
    *,
    expected_dt_ps: float | None = None,
    expected_stride: int | None = None,
) -> ActualSamplingEvidence:
    """Reuse a verified full aligned time axis, or read the artifact normally."""
    record = role_evidence if isinstance(role_evidence, Mapping) else {}
    values = record.get("actual_timestamps_ps")
    if (
        isinstance(values, (list, tuple))
        and record.get("frame_count") is not None
        and len(values) == int(record["frame_count"])
        and str(record.get("role")) == "aligned"
        and record.get("sha256")
        and Path(str(record.get("path"))).resolve() == Path(trajectory).resolve()
        and exact_sha256(Path(trajectory)) == str(record["sha256"])
    ):
        return sampling_evidence_from_timestamps(
            values, expected_dt_ps=expected_dt_ps,
            expected_stride=expected_stride,
        )
    return read_actual_sampling_evidence(
        trajectory, expected_dt_ps=expected_dt_ps,
        expected_stride=expected_stride,
    )


def _trajectory_role_evidence(
    path: Path,
    *,
    role: str,
    source_sha256: str,
    parent_role: str | None = None,
    parent_sha256: str | None = None,
) -> dict[str, Any]:
    """Bind one materialized role to its source and observed frame metadata."""

    evidence: dict[str, Any] = {
        "role": role,
        "path": str(path),
        "sha256": exact_sha256(Path(path)),
        "source_sha256": source_sha256,
        "parent_role": parent_role,
        "parent_sha256": parent_sha256,
        "atom_count": None,
        "frame_count": None,
        "actual_timestamps_ps": [],
        "time_axis_status": "UNAVAILABLE",
    }
    suffix = Path(path).suffix.casefold()
    if suffix in {".xtc", ".trr"}:
        expected_magic = 1995 if suffix == ".xtc" else 1993
        with Path(path).open("rb") as stream:
            actual_magic = stream.read(4)
        if len(actual_magic) != 4 or int.from_bytes(actual_magic, "big") != expected_magic:
            evidence["unavailable_reason"] = "not a GROMACS XDR trajectory"
            return evidence
    try:
        import MDAnalysis as mda

        reader = mda.coordinates.core.reader(str(path))
        try:
            timestamps = [float(reader[index].time) for index in range(len(reader))]
            atom_count = int(reader.n_atoms)
        finally:
            reader.close()
        evidence.update(sampling_evidence_from_timestamps(timestamps).as_dict())
        evidence["atom_count"] = atom_count
    except (ImportError, OSError, ValueError, EOFError, IndexError, TypeError) as exc:
        evidence["unavailable_reason"] = str(exc)
    return evidence


def multichain_geometry_anchor_evidence(
    processed: Mapping[str, Any], *, multimer_mode: bool,
) -> dict[str, Any] | None:
    """Bind multimer preprocessing provenance to materialized trajectory bytes.

    Successful ``whole -> cluster(Multimer_Aggregate) -> mol-center`` processing
    is the upstream owner of receptor assembly. This record binds that policy
    to clustered and Geometry files. Spatial coherence is checked separately
    against the actual Geometry frames at the ligand preparation boundary.
    """

    if type(multimer_mode) is not bool or not multimer_mode:
        return None
    if str(processed.get("trajectory_policy") or "") != MULTIMER_PBC_PIPELINE:
        return None
    geometry_raw = processed.get("geometry")
    clustered_raw = processed.get("clustered")
    roles = processed.get("trajectory_roles")
    if not geometry_raw or not clustered_raw or not isinstance(roles, Mapping):
        return None
    role = roles.get("geometry")
    if not isinstance(role, Mapping) or str(role.get("role") or "") != "geometry":
        return None
    try:
        geometry = Path(str(geometry_raw)).resolve()
        clustered = Path(str(clustered_raw)).resolve()
        role_path = Path(str(role.get("path") or "")).resolve()
        if role_path != geometry or not geometry.is_file() or not clustered.is_file():
            return None
        geometry_sha256 = exact_sha256(geometry)
        if geometry_sha256 != str(role.get("sha256") or ""):
            return None
        clustered_sha256 = exact_sha256(clustered)
    except (OSError, ValueError, TypeError):
        return None
    return {
        "status": "VALID",
        "trajectory_role": "geometry",
        "path": str(geometry),
        "sha256": geometry_sha256,
        "receptor_coherent": True,
        "multimer_mode": True,
        "aggregate_group": str(processed.get("aggregate_group") or "Multimer_Aggregate"),
        "pbc_pipeline": MULTIMER_PBC_PIPELINE,
        "clustered_path": str(clustered),
        "clustered_sha256": clustered_sha256,
    }


def preprocess_trajectory(
    gmx: str,
    tpr: Path,
    xtc: Path,
    index: Path,
    output_dir: Path,
    groups: Mapping[str, int],
    runner: CommandRunner,
    *,
    frame_stride: int = 1,
    start_ps: float | None = None,
    end_ps: float | None = None,
    generate_complex_only: bool = False,
    nojump_enabled: bool = True,
    multimer_mode: bool = False,
    aggregate_group: str = "Multimer_Aggregate",
    capture_effective_reference: bool = False,
) -> dict[str, object]:
    """Materialize an effective trajectory with policy-owned PBC semantics.

    Monomers are reconstructed at the selected interval's native temporal
    resolution: ``whole -> effective-first-frame nojump -> mol-center -> fit``.
    Only after this continuity-preserving sequence may a downstream heavy
    analysis request a performance stride.  Multimers retain their separate
    aggregate ``whole -> cluster -> center -> fit`` policy and are not forced
    through the monomer nojump path.
    """
    if type(multimer_mode) is not bool:
        raise ValueError("多聚体分析选项必须是布尔值。")
    aggregate_id = groups.get(aggregate_group)
    if multimer_mode and aggregate_id is None:
        raise ValueError(f"多聚体分析需要非空的 {aggregate_group} 聚合索引组。")
    if multimer_mode and groups.get("Backbone") is None:
        raise ValueError("多聚体分析需要非空的 Backbone 拟合索引组。")
    start = None if start_ps is None else float(start_ps)
    end = None if end_ps is None else float(end_ps)
    if start is not None and start < 0:
        raise ValueError("Analysis start time must be non-negative")
    if end is not None and end < 0:
        raise ValueError("Analysis end time must be non-negative")
    if start is not None and end is not None and start >= end:
        raise ValueError(
            f"Analysis start time ({start:g} ps) must be earlier than "
            f"end time ({end:g} ps)"
        )
    output_dir.mkdir(parents=True, exist_ok=True)
    centered = output_dir / "md_center.xtc"
    nojump = output_dir / "md_nojump.xtc"
    fitted = output_dir / "md_fit.xtc"
    # ``frame_stride`` is retained in the API for compatibility and recorded
    # in the returned policy metadata, but is intentionally not passed to the
    # raw PBC reconstruction.  Applying ``-skip`` before nojump can hide fast
    # periodic crossings; heavy-analysis downsampling owns it later.
    requested_stride = max(1, int(frame_stride))
    reconstruction_stride = 1
    # The effective first-frame reference is a monomer continuity contract.
    # Multimer analysis deliberately keeps its independently validated
    # whole→cluster→center policy and does not invent a nojump reference.
    pbc_reference: Path | None = None
    if multimer_mode:
        whole = output_dir / "md_whole.xtc"
        clustered = output_dir / "md_cluster.xtc"
        initial_command = [
            gmx, "trjconv", "-s", str(tpr), "-f", str(xtc), "-n", str(index),
            "-o", str(whole), "-pbc", "whole",
        ]
    else:
        initial_command = [
            gmx, "trjconv", "-s", str(tpr), "-f", str(xtc), "-n", str(index),
            "-o", str(output_dir / "md_whole.xtc"), "-pbc", "whole",
        ]
    if start is not None and start > 0:
        initial_command.extend(["-b", f"{start:g}"])
    if end is not None:
        initial_command.extend(["-e", f"{end:g}"])
    runner.run(
        initial_command,
        cwd=output_dir,
        stdin=(
            f"{groups['System']}\n"
            if multimer_mode
            else f"{groups['System']}\n"
        ),
        required_inputs=[tpr, xtc, index],
        expected_outputs=[whole if multimer_mode else output_dir / "md_whole.xtc"],
    )
    raw_whole = whole if multimer_mode else output_dir / "md_whole.xtc"
    if not multimer_mode:
        # Use an effective first-frame structure for every subsequent monomer
        # PBC/fit command. It is generated from the already whole/reconstructed
        # state, never from unprocessed TPR coordinates.
        pbc_reference = output_dir / "effective_pbc_reference.gro"
        runner.run(
            [
                gmx, "trjconv", "-s", str(tpr), "-f", str(raw_whole), "-n", str(index),
                "-o", str(pbc_reference), "-dump", f"{max(0.0, start or 0.0):g}",
            ],
            cwd=output_dir, stdin=f"{groups['System']}\n",
            required_inputs=[tpr, raw_whole, index], expected_outputs=[pbc_reference],
        )
    # Coordinate and topology/run-input roles are intentionally distinct.
    # The effective first-frame GRO is the nojump coordinate reference; the
    # TPR remains the molecule-definition source for ``-pbc mol``.
    molecule_definition_source = tpr
    center_reference = pbc_reference if pbc_reference is not None else tpr
    fit_reference = center_reference

    fit_input = centered
    if multimer_mode:
        runner.run(
            [
                gmx, "trjconv", "-s", str(tpr), "-f", str(whole),
                "-n", str(index), "-o", str(clustered), "-pbc", "cluster",
            ],
            cwd=output_dir,
            stdin=f"{aggregate_id}\n{groups['System']}\n",
            required_inputs=[tpr, whole, index], expected_outputs=[clustered],
        )
        runner.run(
            [
                gmx, "trjconv", "-s", str(tpr), "-f", str(clustered),
                "-n", str(index), "-o", str(centered), "-pbc", "mol",
                "-center", "-ur", "compact",
            ],
            cwd=output_dir,
            stdin=f"{aggregate_id}\n{groups['System']}\n",
            required_inputs=[tpr, clustered, index], expected_outputs=[centered],
        )
        fit_input = centered
    elif nojump_enabled:
        runner.run(
            [gmx, "trjconv", "-s", str(pbc_reference), "-f", str(raw_whole), "-n", str(index),
             "-o", str(nojump), "-pbc", "nojump"],
            cwd=output_dir, stdin=f"{groups['System']}\n",
            required_inputs=[pbc_reference, raw_whole, index], expected_outputs=[nojump],
        )
        runner.run(
            [
                gmx, "trjconv", "-s", str(molecule_definition_source), "-f", str(nojump),
                "-n", str(index), "-o", str(centered), "-pbc", "mol",
                "-center", "-ur", "compact",
            ],
            cwd=output_dir, stdin=f"{groups['Complex']}\n{groups['System']}\n",
            required_inputs=[molecule_definition_source, nojump, index], expected_outputs=[centered],
        )
        fit_input = centered
    else:
        runner.run(
            [
                gmx, "trjconv", "-s", str(molecule_definition_source), "-f", str(raw_whole),
                "-n", str(index), "-o", str(centered), "-pbc", "mol",
                "-center", "-ur", "compact",
            ],
            cwd=output_dir, stdin=f"{groups['Complex']}\n{groups['System']}\n",
            required_inputs=[molecule_definition_source, raw_whole, index], expected_outputs=[centered],
        )
        fit_input = centered
    fit_group = (
        groups["Backbone"]
        if groups.get("Backbone") is not None
        else groups["Solute"]
    )
    geometry_reference = output_dir / "geometry_reference.gro"
    runner.run(
        [
            gmx, "trjconv", "-s", str(tpr), "-f", str(centered),
            "-n", str(index), "-o", str(geometry_reference), "-dump",
            f"{max(0.0, start or 0.0):g}",
        ],
        cwd=output_dir, stdin=f"{groups['System']}\n",
        required_inputs=[tpr, centered, index], expected_outputs=[geometry_reference],
    )
    runner.run(
        [gmx, "trjconv", "-s", str(fit_reference), "-f", str(fit_input), "-n", str(index),
         "-o", str(fitted), "-fit", "rot+trans"],
        cwd=output_dir, stdin=f"{fit_group}\n{groups['System']}\n",
        required_inputs=[fit_reference, fit_input, index], expected_outputs=[fitted],
    )
    # Some classic analysis tools (notably rmsf and mdmat) do not expose a
    # switch that disables topology-based molecule reconstruction.  Give those
    # tools a PBC-neutral structure taken from the already corrected trajectory
    # instead of the original TPR whose molecule layout triggered mshift.cpp.
    reference = output_dir / "analysis_reference.gro"
    runner.run(
        [
            gmx, "trjconv", "-s", str(fit_reference), "-f", str(fitted),
            "-n", str(index), "-o", str(reference), "-dump",
            f"{max(0.0, start or 0.0):g}",
        ],
        cwd=output_dir, stdin=f"{groups['System']}\n",
        required_inputs=[fit_reference, fitted, index], expected_outputs=[reference],
    )
    source_sha256 = exact_sha256(Path(xtc))
    geometry_evidence = _trajectory_role_evidence(
        centered, role="geometry", source_sha256=source_sha256,
    )
    aligned_evidence = _trajectory_role_evidence(
        fitted, role="aligned", source_sha256=source_sha256,
        parent_role="geometry", parent_sha256=geometry_evidence["sha256"],
    )
    result = {
        "geometry": centered,
        "aligned": fitted,
        "geometry_reference": geometry_reference,
        "centered": centered,
        "fitted": fitted,
        "trajectory_roles": {
            "geometry": geometry_evidence,
            "aligned": aligned_evidence,
        },
        "reference": reference,
        "reconstruction_stride": reconstruction_stride,
        "requested_stride": requested_stride,
        "trajectory_policy": MonomerTrajectoryPolicy().pipeline if not multimer_mode else MultimerTrajectoryPolicy().pipeline,
        "aggregate_group": aggregate_group if multimer_mode else None,
        "reference_roles": {
            "nojump_coordinate_reference": (
                str(pbc_reference) if pbc_reference is not None else None
            ),
            "molecule_definition_source": str(molecule_definition_source),
            "center_reference": str(center_reference),
            "fit_reference": str(fit_reference),
            "rmsd_reference": (
                "effective_analysis_trajectory_frame_0"
                if capture_effective_reference else str(reference)
            ),
        },
    }
    if pbc_reference is not None:
        result["pbc_reference"] = pbc_reference
    if capture_effective_reference:
        result["effective_reference_evidence"] = capture_effective_first_frame(
            fitted, output_dir, requested_start_ps=start, requested_end_ps=end,
            frame_stride=reconstruction_stride,
            pbc_policy=MultimerTrajectoryPolicy().pipeline if multimer_mode else (
                MonomerTrajectoryPolicy().pipeline if nojump_enabled else "whole -> mol-center"),
            fit_policy=f"rot+trans; group_index={fit_group}",
            aligned_evidence=aligned_evidence)
    if multimer_mode:
        result["whole"] = whole
        result["clustered"] = clustered
    elif nojump_enabled:
        result["nojump"] = nojump
    if generate_complex_only:
        complex_only = output_dir / "complex_fit.xtc"
        runner.run(
            [
                gmx, "trjconv", "-s", str(fit_reference), "-f", str(fitted),
                "-n", str(index), "-o", str(complex_only),
            ],
            cwd=output_dir, stdin=f"{groups['Complex']}\n",
            required_inputs=[tpr, fitted, index], expected_outputs=[complex_only],
        )
        result["complex"] = complex_only
    return result


def _multichain_ligand_anchor_validation(
    evidence: Mapping[str, Any] | bool | None,
    *,
    topology: Path,
    geometry: Path,
    receptor_chain_partition: Mapping[str, Any],
) -> dict[str, Any]:
    """Bind upstream provenance and actual chain-image geometry to the anchor."""
    import operator
    import numpy as np
    from .periodic_assembly import (
        MULTICHAIN_ANCHOR_POLICY_VERSION, _minimum_image,
        _nearest_alternative_lattice_distance,
    )

    base = {
        "policy_version": MULTICHAIN_ANCHOR_POLICY_VERSION,
        "status": "UNVERIFIED",
        "code": "MULTICHAIN_LIGAND_ANCHOR_UNVERIFIED",
        "trajectory_role": "geometry",
        "receptor_chain_partition": dict(receptor_chain_partition),
    }
    if not isinstance(evidence, Mapping):
        return {
            **base,
            "reason": "upstream multimer Geometry receptor-coherence evidence is absent",
        }
    supplied = dict(evidence)
    role = str(supplied.get("trajectory_role") or supplied.get("role") or "")
    coherent = supplied.get("receptor_coherent") is True
    valid_status = str(supplied.get("status") or "").upper() in {"VALID", "VALIDATED", "SUCCESS"}
    required = ("path", "sha256", "clustered_path", "clustered_sha256", "aggregate_group")
    valid = (
        coherent and valid_status and role in {"geometry", "GeometryAnalysisTrajectory"}
        and all(supplied.get(key) for key in required)
        and supplied.get("multimer_mode") is True
        and supplied.get("pbc_pipeline") == MULTIMER_PBC_PIPELINE
    )
    if valid:
        try:
            valid = Path(str(supplied["path"])).resolve() == Path(geometry).resolve()
        except (OSError, ValueError, TypeError):
            valid = False
    if valid:
        # Reuse the production provenance boundary, then compare both file
        # digests before inspecting actual chain-image geometry.
        verified = multichain_geometry_anchor_evidence({
            "geometry": geometry,
            "clustered": supplied["clustered_path"],
            "trajectory_policy": supplied["pbc_pipeline"],
            "aggregate_group": supplied["aggregate_group"],
            "trajectory_roles": {"geometry": {
                "role": "geometry", "path": supplied["path"], "sha256": supplied["sha256"],
            }},
        }, multimer_mode=True)
        valid = verified is not None and verified["clustered_sha256"] == str(supplied["clustered_sha256"])
    if not valid:
        return {
            **base,
            "reason": "upstream evidence does not prove a coherent multimer Geometry receptor",
            "evidence": supplied,
        }
    diagnostics: dict[str, Any] = {
        "geometry_sha256": verified["sha256"],
        "frame_count": 0,
        "checked_chain_ids": [],
        "maximum_image_discrepancy_angstrom": 0.0,
        "minimum_alternative_image_margin_angstrom": None,
    }

    def unverified(reason: str, **details: Any) -> dict[str, Any]:
        return {**base, "reason": reason, "evidence": supplied, **diagnostics, **details}

    try:
        partition = receptor_chain_partition
        chains = partition.get("chains")
        if (
            partition.get("status") != "VALID"
            or partition.get("exact_union") is not True
            or partition.get("pairwise_disjoint") is not True
            or not isinstance(chains, list)
            or len(chains) < 2
            or partition.get("chain_count") != len(chains)
        ):
            return unverified("receptor chain partition is incomplete or overlapping")
        receptor_indices = [operator.index(item) for item in partition["atom_indices"]]
        chain_indices: list[list[int]] = []
        chain_ids: list[str] = []
        for chain in chains:
            indices = [operator.index(item) for item in chain["atom_indices"]]
            chain_id = str(chain["component_id"])
            if not indices or len(indices) != len(set(indices)) or not chain_id or chain_id in chain_ids:
                return unverified("receptor chain membership is empty, duplicated, or unnamed", failed_chain_id=chain_id)
            chain_indices.append(indices)
            chain_ids.append(chain_id)
        diagnostics["checked_chain_ids"] = chain_ids
        if (
            len(receptor_indices) != len(set(receptor_indices))
            or set().union(*(set(items) for items in chain_indices)) != set(receptor_indices)
            or sum(map(len, chain_indices)) != len(receptor_indices)
        ):
            return unverified("receptor chains do not exactly and disjointly cover Receptor")

        import MDAnalysis as mda

        universe = mda.Universe(str(topology), str(geometry))
        try:
            atom_count = len(universe.atoms)
            if any(index < 1 or index > atom_count for index in receptor_indices):
                return unverified("receptor atom indices are outside the topology", atom_count=atom_count)
            zero_based = [np.asarray(indices, dtype=np.intp) - 1 for indices in chain_indices]
            for frame_index, timestep in enumerate(universe.trajectory):
                diagnostics["frame_count"] = frame_index + 1
                coordinates = np.asarray(universe.atoms.positions, dtype=np.float64)
                if not np.all(np.isfinite(coordinates)):
                    return unverified("Geometry coordinates are non-finite", failed_frame=frame_index)
                cell = np.asarray(timestep.triclinic_dimensions, dtype=np.float64)
                if (
                    cell.shape != (3, 3)
                    or not np.all(np.isfinite(cell))
                    or float(np.linalg.det(cell)) <= np.finfo(np.float64).tiny
                ):
                    return unverified("Geometry cell is missing, non-finite, singular, or left-handed", failed_frame=frame_index)
                tolerance = np.finfo(np.float32).eps * max(1.0, float(np.max(np.abs(cell)))) * 128.0
                primary_cog = coordinates[zero_based[0]].mean(axis=0)
                for chain_id, indices in zip(chain_ids[1:], zero_based[1:], strict=True):
                    displacement = coordinates[indices].mean(axis=0) - primary_cog
                    nearest, shift, tie = _minimum_image(displacement, cell)
                    nearest_length = float(np.linalg.norm(nearest))
                    alternative_length = _nearest_alternative_lattice_distance(nearest, cell)
                    alternative_margin = alternative_length - nearest_length
                    previous_margin = diagnostics["minimum_alternative_image_margin_angstrom"]
                    diagnostics["minimum_alternative_image_margin_angstrom"] = (
                        alternative_margin if previous_margin is None
                        else min(previous_margin, alternative_margin)
                    )
                    difference = float(np.linalg.norm(displacement - nearest))
                    diagnostics["maximum_image_discrepancy_angstrom"] = max(
                        diagnostics["maximum_image_discrepancy_angstrom"], difference,
                    )
                    length_excess = float(np.linalg.norm(displacement) - nearest_length)
                    details = {
                        "failed_frame": frame_index,
                        "failed_chain_id": chain_id,
                        "image_length_excess_angstrom": length_excess,
                        "image_shift": shift.tolist(),
                        "image_tie": bool(tie),
                        "alternative_image_margin_angstrom": alternative_margin,
                        "precision_tolerance_angstrom": float(tolerance),
                    }
                    if length_excess > tolerance:
                        return unverified("Receptor chains are split across periodic images", **details)
                    if tie or alternative_margin <= tolerance or np.any(shift) or difference > tolerance:
                        return unverified("Receptor chain image is ambiguous at trajectory precision", **details)
        finally:
            universe.trajectory.close()
    except Exception as exc:
        return unverified("Geometry chain-image validation could not be completed", error=str(exc))
    if diagnostics["frame_count"] < 1:
        return unverified("Geometry trajectory has no frames")
    return {
        **base,
        "status": "VALIDATED",
        "code": "MULTICHAIN_LIGAND_ANCHOR_VALIDATED",
        "evidence": supplied,
        **diagnostics,
    }


def prepare_v10_spatial_analysis_trajectories(
    gmx: str,
    tpr: Path,
    geometry: Path,
    geometry_reference: Path,
    index: Path,
    output_dir: Path,
    groups: Mapping[str, int | None],
    runner: CommandRunner,
    *,
    system_type: str = "protein-ligand",
    sasa_assembly_policy: str = "auto",
    prepare_sasa: bool,
    prepare_ligand_pose: bool,
    multichain_geometry_evidence: Mapping[str, Any] | bool | None = None,
) -> dict[str, Any]:
    """Build V10-only periodic images while keeping V9 geometry/aligned roles."""

    from .periodic_assembly import (
        _receptor_anchor_partition, discover_sasa_spatial_components, resolve_sasa_assembly_policy,
        write_sasa_assembly_trajectory, write_receptor_relative_ligand_trajectory,
    )
    from workflow.system_builder import read_index_atom_groups

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    groups_by_name = read_index_atom_groups(Path(index))
    result: dict[str, Any] = {
        "trajectory_roles": {},
        "analysis_commands": {},
        "sasa_spatial_definition": None,
        "ligand_image_definition": None,
    }

    if prepare_sasa:
        spatial = discover_sasa_spatial_components(Path(index))
        from .periodic_assembly import surface_membership_hash
        spatial_membership_hash = (
            surface_membership_hash(spatial.get("surface_atom_indices") or ())
            if spatial.get("surface_atom_indices") else None
        )
        policy = resolve_sasa_assembly_policy(
            system_type=system_type,
            component_count=1 + len(spatial.get("components") or ()),
            requested=sasa_assembly_policy,
        )
        definition = {**spatial, "assembly_policy": policy}
        definition["membership_sha256"] = spatial_membership_hash
        if spatial.get("status") != "VALID" or policy.get("status") != "SUPPORTED":
            definition.update({
                "status": (
                    "INVALID" if spatial.get("status") != "VALID" else "UNSUPPORTED"
                ),
                "code": spatial.get("code") if spatial.get("status") != "VALID" else policy.get("code"),
                "geometry_validation_status": "INVALID",
                "fitting_applied": False,
            })
        else:
            assembled_path = output_dir / "sasa_analysis.trr"
            evidence = write_sasa_assembly_trajectory(
                Path(tpr), Path(geometry), assembled_path,
                anchor_components=spatial["anchor_components"],
                components=spatial["components"],
                surface_atom_indices=spatial["surface_atom_indices"],
                policy=SASA_IMAGE_POLICY_ID,
            )
            definition.update(evidence)
            definition["receptor_chain_partition"] = spatial.get(
                "receptor_chain_partition", evidence.get("receptor_chain_partition")
            )
            definition.update({
                "membership_sha256": spatial_membership_hash,
                "geometry_validation_status": evidence.get("geometry_validation_status"),
                "trajectory_role": "SASAAnalysisTrajectory",
                "fitting_applied": False,
                # Keep final-coordinate evidence alongside the spatial
                # definition so downstream trust validation can reopen the
                # exact output rather than relying on jump diagnostics alone.
                "sasa_compactness_evidence": {
                    "path": evidence.get("path"),
                    "topology_path": evidence.get("topology_path"),
                    "source_path": evidence.get("source_path"),
                    "frame_evidence": evidence.get("frame_evidence"),
                    "component_frame_evidence": evidence.get("component_frame_evidence"),
                    "component_topology_validation": evidence.get("component_topology_validation"),
                },
            })
            if evidence.get("status") == "VALID":
                admit = getattr(runner, "admit_native", None)
                if callable(admit):
                    admit(assembled_path, parent=geometry, evidence=evidence, role="SASAAnalysisTrajectory")
                result["sasa_analysis_trajectory"] = assembled_path
                result["trajectory_roles"]["SASAAnalysisTrajectory"] = evidence
        result["sasa_spatial_definition"] = definition

    if prepare_ligand_pose:
        receptor_group = next(
            (name for name in ("Receptor", "Protein", "Nucleic") if groups.get(name) is not None),
            None,
        )
        ligand_groups = sorted(
            (name for name in groups
             if name.startswith("Ligand_Component_")
             and name.removeprefix("Ligand_Component_").isdigit()
             and groups.get(name) is not None),
            key=lambda name: int(name.removeprefix("Ligand_Component_")),
        )
        if not ligand_groups:
            ligand_groups = sorted(
                name for name in groups_by_name
                if name.startswith("Ligand_") and name != "Ligand_Heavy"
                and not name.endswith("_Heavy") and groups.get(name) is not None
            )
        if receptor_group is None or not ligand_groups:
            result["ligand_image_definition"] = {
                "status": "INVALID", "code": "LIGAND_RELATIVE_IMAGE_UNAVAILABLE",
                "trajectory_role": "ReceptorRelativeLigandTrajectory",
                "reason": "receptor anchor or selected ligand component groups are absent",
            }
        else:
            receptor_indices = list(groups_by_name.get(receptor_group) or ())
            _chain_anchors, receptor_chain_partition = _receptor_anchor_partition(
                groups_by_name, receptor_group,
            )
            target_specs = [
                {"component_id": name, "role": "selected_ligand",
                 "atom_indices": list(groups_by_name.get(name) or ())}
                for name in ligand_groups
            ]
            selected = set(receptor_indices)
            for item in target_specs:
                selected.update(map(int, item["atom_indices"]))
            receptor_members = set(map(int, receptor_indices))
            target_overlap = sorted({
                int(index)
                for item in target_specs for index in item["atom_indices"]
                if int(index) in receptor_members
            })
            anchor_validation = (
                _multichain_ligand_anchor_validation(
                    multichain_geometry_evidence,
                    topology=Path(tpr),
                    geometry=Path(geometry),
                    receptor_chain_partition=receptor_chain_partition,
                )
                if int(receptor_chain_partition.get("chain_count") or 0) > 1
                else {
                    "status": "NOT_APPLICABLE", "code": "SINGLE_RECEPTOR_ANCHOR",
                    "trajectory_role": "geometry",
                    "receptor_chain_partition": receptor_chain_partition,
                }
            )
            if receptor_chain_partition.get("status") == "INVALID":
                evidence = {
                    "status": "INVALID",
                    "code": "MULTICHAIN_RECEPTOR_PARTITION_INVALID",
                    "reason": "Protein_Chain_* groups do not exactly and disjointly partition Receptor",
                    "receptor_chain_partition": receptor_chain_partition,
                    "anchor_validation": anchor_validation,
                }
            elif anchor_validation.get("status") == "UNVERIFIED":
                evidence = {
                    "status": "INVALID",
                    "code": "MULTICHAIN_LIGAND_ANCHOR_UNVERIFIED",
                    "reason": anchor_validation.get("reason"),
                    "receptor_chain_partition": receptor_chain_partition,
                    "anchor_validation": anchor_validation,
                }
            elif target_overlap:
                evidence = {
                    "status": "INVALID", "code": "LIGAND_RELATIVE_IMAGE_UNAVAILABLE",
                    "reason": "a selected ligand group overlaps Receptor",
                    "overlap_atom_indices": target_overlap,
                    "receptor_chain_partition": receptor_chain_partition,
                    "anchor_validation": anchor_validation,
                }
            elif any(not item["atom_indices"] for item in target_specs):
                evidence = {
                    "status": "INVALID", "code": "LIGAND_RELATIVE_IMAGE_UNAVAILABLE",
                    "reason": "a selected ligand group has no materialized atoms",
                    "receptor_chain_partition": receptor_chain_partition,
                    "anchor_validation": anchor_validation,
                }
            else:
                assembled_path = output_dir / "receptor_relative_unfitted.trr"
                evidence = write_receptor_relative_ligand_trajectory(
                    Path(tpr), Path(geometry), assembled_path,
                    anchor_components=[{
                        "component_id": receptor_group,
                        "role": "receptor_anchor",
                        "atom_indices": receptor_indices,
                    }],
                    components=target_specs,
                    surface_atom_indices=sorted(selected),
                    policy="TEMPORAL_RECEPTOR_RELATIVE_NEAREST_IMAGE_CONTINUITY",
                )
                evidence["receptor_chain_partition"] = receptor_chain_partition
                evidence["anchor_validation"] = anchor_validation
                evidence["anchor_validation_code"] = anchor_validation["code"]
                if anchor_validation.get("policy_version"):
                    evidence["anchor_validation_policy"] = {
                        "policy_version": anchor_validation["policy_version"],
                        "multichain_valid_code": "MULTICHAIN_LIGAND_ANCHOR_VALIDATED",
                        "multichain_unverified_code": "MULTICHAIN_LIGAND_ANCHOR_UNVERIFIED",
                    }
                if (
                    evidence.get("status") == "VALID"
                    and anchor_validation.get("code") == "MULTICHAIN_LIGAND_ANCHOR_VALIDATED"
                ):
                    evidence["assembly_code"] = evidence.get("code")
                    evidence["code"] = "MULTICHAIN_LIGAND_ANCHOR_VALIDATED"
            if evidence.get("status") == "VALID":
                admit = getattr(runner, "admit_native", None)
                if callable(admit):
                    admit(assembled_path, parent=geometry, evidence=evidence, role="ReceptorRelativeUnfitted")
                output_path = output_dir / "receptor_relative_ligand.xtc"
                command = [
                    gmx, "trjconv", "-s", str(geometry_reference), "-f", str(assembled_path),
                    "-n", str(index), "-o", str(output_path), "-fit", "rot+trans",
                ]
                runner.run(
                    command, cwd=output_dir,
                    stdin=f"{groups['Backbone']}\n{groups['System']}\n",
                    required_inputs=[geometry_reference, assembled_path, index],
                    expected_outputs=[output_path],
                )
                relative_evidence = _trajectory_role_evidence(
                    output_path, role="ReceptorRelativeLigandTrajectory",
                    source_sha256=str(evidence["source_sha256"]),
                    parent_role="geometry", parent_sha256=str(evidence["parent_sha256"]),
                )
                relative_evidence.update({
                    "unfitted_assembly_sha256": evidence["sha256"],
                    "assembly_validation": evidence,
                    "fit_policy": "rot+trans against receptor Backbone reference",
                    "fit_command": command,
                })
                result["receptor_relative_ligand_trajectory"] = output_path
                result["trajectory_roles"]["ReceptorRelativeLigandTrajectory"] = relative_evidence
                result["analysis_commands"]["receptor_relative_ligand_fit"] = command
                result["ligand_image_definition"] = {
                    **evidence,
                    **{
                        key: value for key, value in relative_evidence.items()
                        if key in {"sha256", "path", "atom_count", "frame_count", "actual_timestamps_ps", "time_axis_status"}
                    },
                    "status": evidence["status"],
                    "trajectory_role": "ReceptorRelativeLigandTrajectory",
                    "image_anchor": receptor_group,
                    "mapping_policy": "continuous minimum-image unwrapping of ligand-minus-receptor displacement",
                    "pocket_tether": False,
                    "observable": "protein-aligned ligand positional motion",
                    "minimum_image_mapping_heuristic": True,
                    "fit_command": command,
                    "fit_policy": relative_evidence["fit_policy"],
                }
            else:
                result["ligand_image_definition"] = {
                    **evidence,
                    "trajectory_role": "ReceptorRelativeLigandTrajectory",
                    "image_anchor": receptor_group,
                    "mapping_policy": "continuous minimum-image unwrapping of ligand-minus-receptor displacement",
                    "pocket_tether": False,
                    "observable": "protein-aligned ligand positional motion",
                }
    return result


def prepare_heavy_analysis_trajectory(
    gmx: str,
    tpr: Path,
    fitted: Path,
    index: Path,
    output_dir: Path,
    groups: Mapping[str, int],
    runner: CommandRunner,
    *,
    estimated_frames: int | None,
    max_frames: int = 0,
    sampling_mode: str = "auto",
    source_interval_frames: int | None = None,
    planned_stride: int | None = None,
) -> dict[str, object]:
    """Create one shared uniformly sampled trajectory for heavy analyses.

    PCA, clustering and DCCM cover the complete selected time window using
    this downstream materialization.  Residue ``mdmat`` remains on Geometry.
    A limit of zero keeps every preprocessed frame for the explicit full-frame
    precision profile.
    """
    if sampling_mode not in {"auto", "full", "capped"}:
        raise ValueError("sampling_mode must be auto, full, or capped")
    # The sampling plan owns the stride.  ``estimated_frames`` is retained for
    # older direct callers; it must never stand in for the source interval count
    # when a canonical plan is supplied.
    source_count = source_interval_frames if source_interval_frames is not None else estimated_frames
    total = None if source_count is None else max(0, int(source_count))
    requested_limit = max(0, int(max_frames))
    limit = 0 if sampling_mode == "full" else requested_limit
    if planned_stride is not None and int(planned_stride) < 1:
        raise ValueError("planned stride must be positive")
    stride = (
        int(planned_stride) if planned_stride is not None else
        max(1, math.ceil(total / limit)) if limit and total is not None else 1
    )
    if limit and total is not None and math.ceil(total / stride) > limit:
        raise ValueError("planned stride does not realize requested frame cap")
    if limit == 0 or total is None or stride == 1:
        return {
            "trajectory": fitted,
            "frame_stride": 1,
            "estimated_input_frames": total,
            "estimated_output_frames": total,
            "max_frames": limit,
            "requested_max_frames": requested_limit,
            "sampling_mode": sampling_mode,
            "sampling_policy": "full",
            "shared": False,
        }
    output_dir.mkdir(parents=True, exist_ok=True)
    output = output_dir / "heavy_uniform.xtc"
    runner.run(
        [
            gmx, "trjconv", "-s", str(tpr), "-f", str(fitted),
            "-n", str(index), "-o", str(output), "-skip", str(stride),
        ],
        cwd=output_dir, stdin=f"{groups['System']}\n",
        required_inputs=[tpr, fitted, index], expected_outputs=[output],
    )
    return {
        "trajectory": output,
        "frame_stride": stride,
        "estimated_input_frames": total,
        "estimated_output_frames": math.ceil(total / stride),
        "max_frames": limit,
        "requested_max_frames": requested_limit,
        "sampling_mode": sampling_mode,
        "sampling_policy": "capped",
        "shared": True,
    }


def validate_heavy_sampling_cap(
    heavy_sampling: Mapping[str, object], actual_sampling: Mapping[str, object],
) -> None:
    """Require measured frames for a sampled artifact and reject any cap overrun."""

    limit = int(heavy_sampling.get("max_frames") or 0)
    if limit <= 0:
        return
    raw_count = actual_sampling.get("frame_count")
    try:
        count = None if raw_count is None else int(raw_count)
    except (TypeError, ValueError) as exc:
        raise ValidationError(
            "SAMPLING_EVIDENCE_UNAVAILABLE: materialized heavy frame count is invalid"
        ) from exc
    if count is None or count < 1:
        raise ValidationError(
            "SAMPLING_EVIDENCE_UNAVAILABLE: requested heavy-analysis frame limit "
            "cannot be verified from a materialized frame count"
        )
    if count is not None and count > limit:
        raise ValidationError(
            "SAMPLING_CAP_NOT_REALIZED: materialized heavy trajectory has "
            f"{count} frames, exceeding the requested cap of {limit}"
        )


def prepare_full_viewer_trajectory(
    gmx: str,
    tpr: Path,
    trajectory: Path,
    index: Path,
    output_dir: Path,
    groups: Mapping[str, int | None],
    runner: CommandRunner,
    *,
    multimer_mode: bool = False,
    aggregate_group: str = "Multimer_Aggregate",
) -> dict[str, Any]:
    """Prepare a PBC-corrected, fitted, full-frame trajectory for VMD.

    This path is deliberately independent of analysis sampling.  It never adds
    ``-skip`` or ``-dt`` and therefore preserves every frame stored in the input
    trajectory.  PBC nojump and rotational fitting remain separate GROMACS
    commands for GROMACS 2024+ compatibility.
    """
    if type(multimer_mode) is not bool:
        raise ValueError("多聚体显示选项必须是布尔值。")
    system_group = groups.get("System")
    complex_group = groups.get("Complex")
    multimer_group = groups.get(aggregate_group)
    center_group = multimer_group if multimer_mode else complex_group
    if center_group is None and not multimer_mode:
        center_group = groups.get("Solute")
    fit_group = groups.get("Backbone")
    if fit_group is None:
        fit_group = groups.get("Receptor")
    if fit_group is None:
        fit_group = groups.get("Solute")
    if multimer_mode and multimer_group is None:
        raise ValueError(f"多聚体显示需要非空的 {aggregate_group} 聚合索引组。")
    if system_group is None or center_group is None or fit_group is None:
        raise ValueError(
            "完整轨迹查看需要非空的 System、居中和拟合索引组。"
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    intermediate = output_dir / "intermediate"
    intermediate.mkdir(parents=True, exist_ok=True)
    whole = intermediate / "viewer_whole.xtc"
    pbc_reference = intermediate / "viewer_pbc_reference.gro"
    centered = intermediate / "viewer_center.xtc"
    fitted = output_dir / "viewer_full.xtc"
    structure = output_dir / "viewer_structure.gro"

    if multimer_mode:
        clustered = intermediate / "viewer_cluster.xtc"
        runner.run(
            [
                gmx, "trjconv", "-s", str(tpr), "-f", str(trajectory),
                "-n", str(index), "-o", str(whole), "-pbc", "whole",
            ],
            cwd=output_dir,
            stdin=f"{system_group}\n",
            required_inputs=[tpr, trajectory, index],
            expected_outputs=[whole],
        )
        runner.run(
            [
                gmx, "trjconv", "-s", str(tpr), "-f", str(whole),
                "-n", str(index), "-o", str(clustered), "-pbc", "cluster",
            ],
            cwd=output_dir,
            stdin=f"{multimer_group}\n{system_group}\n",
            required_inputs=[tpr, whole, index],
            expected_outputs=[clustered],
        )
        pbc_input = clustered
        pbc_stdin = f"{system_group}\n"
        runner.run(
            [
                gmx, "trjconv", "-s", str(tpr), "-f", str(pbc_input),
                "-n", str(index), "-o", str(pbc_reference), "-dump", "0",
            ],
            cwd=output_dir,
            stdin=pbc_stdin,
            required_inputs=[tpr, pbc_input, index],
            expected_outputs=[pbc_reference],
        )
        runner.run(
            [
                gmx, "trjconv", "-s", str(tpr), "-f", str(clustered),
                "-n", str(index), "-o", str(centered), "-pbc", "mol",
                "-center", "-ur", "compact",
            ],
            cwd=output_dir,
            stdin=f"{center_group}\n{system_group}\n",
            required_inputs=[tpr, clustered, index],
            expected_outputs=[centered],
        )
        fit_input = centered
    else:
        runner.run(
            [
                gmx, "trjconv", "-s", str(tpr), "-f", str(trajectory),
                "-n", str(index), "-o", str(whole), "-pbc", "whole",
            ],
            cwd=output_dir,
            stdin=f"{system_group}\n",
            required_inputs=[tpr, trajectory, index],
            expected_outputs=[whole],
        )
        runner.run(
            [
                gmx, "trjconv", "-s", str(tpr), "-f", str(whole),
                "-n", str(index), "-o", str(pbc_reference), "-dump", "0",
            ],
            cwd=output_dir,
            stdin=f"{system_group}\n",
            required_inputs=[tpr, whole, index],
            expected_outputs=[pbc_reference],
        )
        nojump = intermediate / "viewer_nojump.xtc"
        runner.run(
            [
                gmx, "trjconv", "-s", str(pbc_reference), "-f", str(whole),
                "-n", str(index), "-o", str(nojump), "-pbc", "nojump",
            ],
            cwd=output_dir,
            stdin=f"{system_group}\n",
            required_inputs=[pbc_reference, whole, index],
            expected_outputs=[nojump],
        )
        runner.run(
            [
                gmx, "trjconv", "-s", str(tpr), "-f", str(nojump),
                "-n", str(index), "-o", str(centered), "-pbc", "mol",
                "-center", "-ur", "compact",
            ],
            cwd=output_dir,
            stdin=f"{center_group}\n{system_group}\n",
            required_inputs=[tpr, nojump, index],
            expected_outputs=[centered],
        )
        fit_input = centered
    runner.run(
        [
            gmx, "trjconv", "-s", str(pbc_reference), "-f", str(fit_input),
            "-n", str(index), "-o", str(fitted), "-fit", "rot+trans",
        ],
        cwd=output_dir,
        stdin=f"{fit_group}\n{system_group}\n",
        required_inputs=[pbc_reference, fit_input, index],
        expected_outputs=[fitted],
    )
    runner.run(
        [
            gmx, "trjconv", "-s", str(pbc_reference), "-f", str(fitted),
            "-n", str(index), "-o", str(structure), "-dump", "0",
        ],
        cwd=output_dir,
        stdin=f"{system_group}\n",
        required_inputs=[pbc_reference, fitted, index],
        expected_outputs=[structure],
    )
    outputs = {
        "pbc_reference": pbc_reference,
        "nojump_coordinate_reference": pbc_reference,
        "molecule_definition_source": tpr,
        "viewer_trajectory_identity": "ViewerTrajectory != ScientificTrajectory",
        "viewer_pbc_reference_roles": {
            "nojump_coordinate_reference": str(pbc_reference),
            "molecule_definition_source": str(tpr),
            "mol_pbc_run_input": str(tpr),
        },
        "centered": centered,
        "fitted": fitted,
        "structure": structure,
        "index": index,
    }
    if multimer_mode:
        outputs["whole"] = whole
        outputs["clustered"] = clustered
    else:
        outputs["whole"] = whole
        outputs["nojump"] = nojump
    return outputs
