"""Time-window and output helpers for covariance-eigenvector convergence checks."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from .provenance import digest_json


def split_half_time_windows(timestamps_ps: Sequence[float]) -> dict[str, Any]:
    """Split strictly ordered sampled frames without duplicating the midpoint.

    The boundary is halfway between adjacent observed timestamps, so GROMACS
    `-b`/`-e` inclusive filters assign each sampled frame to exactly one half.
    """

    times = np.asarray(timestamps_ps, dtype=float)
    if times.ndim != 1 or times.size < 4 or not np.all(np.isfinite(times)):
        return {"status": "INSUFFICIENT_DATA", "reason": "at least four finite timestamps are required"}
    differences = np.diff(times)
    if not np.all(differences > 0):
        return {"status": "INVALID_TIME_AXIS", "reason": "timestamps must be strictly increasing"}
    midpoint = int(times.size // 2)
    boundary = float((times[midpoint - 1] + times[midpoint]) / 2.0)
    return {
        "status": "CALCULATED",
        "split_boundary_ps": boundary,
        "first_half": {
            "start_ps": float(times[0]),
            "end_ps": boundary,
            "frame_count": midpoint,
        },
        "second_half": {
            "start_ps": boundary,
            "end_ps": float(times[-1]),
            "frame_count": int(times.size - midpoint),
        },
        "total_frame_count": int(times.size),
        "inclusive_filters_nonoverlapping": True,
    }


def build_covariance_half_command(
    gmx: str,
    tpr: Path,
    trajectory: Path,
    index: Path,
    eigenvalue_output: Path,
    eigenvector_output: Path,
    *,
    start_ps: float,
    end_ps: float,
    last_mode: int,
    fit_flags: Sequence[str] = (),
    mass_weighting_flag: Sequence[str] = (),
    pbc_flag: str | None = None,
) -> list[str]:
    """Build one half-window covar command with shared scientific options."""

    if not math.isfinite(float(start_ps)) or not math.isfinite(float(end_ps)) or start_ps >= end_ps:
        raise ValueError("covariance half-window must be finite and increasing")
    if int(last_mode) < 1:
        raise ValueError("covariance half-window must retain at least one mode")
    command = [
        str(gmx), "covar", "-s", str(tpr), "-f", str(trajectory), "-n", str(index),
        "-o", str(eigenvalue_output), "-v", str(eigenvector_output),
        "-last", str(int(last_mode)),
        *[str(flag) for flag in fit_flags],
        *[str(flag) for flag in mass_weighting_flag],
    ]
    if pbc_flag and str(pbc_flag) not in command:
        command.append(str(pbc_flag))
    command.extend(["-b", f"{float(start_ps):.12g}", "-e", f"{float(end_ps):.12g}"])
    return command


def build_anaeig_overlap_command(
    gmx: str,
    tpr: Path,
    index: Path,
    first_eigenvectors: Path,
    second_eigenvectors: Path,
    overlap_output: Path,
    *,
    first_mode: int = 1,
    last_mode: int = 2,
) -> list[str]:
    """Build GROMACS' native covariance eigenvector-overlap command."""

    if int(first_mode) < 1 or int(last_mode) < int(first_mode):
        raise ValueError("eigenvector mode range must be positive and increasing")
    return [
        str(gmx), "anaeig", "-s", str(tpr), "-n", str(index),
        "-v", str(first_eigenvectors), "-v2", str(second_eigenvectors),
        "-first", str(int(first_mode)), "-last", str(int(last_mode)),
        "-over", str(overlap_output),
    ]


def covariance_options_digest(
    *,
    fit_reference_hash: str,
    fit_group: str,
    measure_group: str,
    atom_mapping_hash: str,
    mass_weighting: bool,
    pbc_policy: str,
    fit_flags: Sequence[str],
    pbc_flag: str | None,
) -> str:
    return digest_json({
        "fit_reference_hash": fit_reference_hash,
        "fit_group": fit_group,
        "measure_group": measure_group,
        "atom_mapping_hash": atom_mapping_hash,
        "mass_weighting": bool(mass_weighting),
        "pbc_policy": str(pbc_policy),
        "fit_flags": [str(item) for item in fit_flags],
        "pbc_flag": pbc_flag,
    })


def parse_gmx_anaeig_overlap(
    path: Path,
    *,
    expected_modes: int,
) -> dict[str, Any]:
    """Read GROMACS' numeric ``-over`` series for a covariance subspace.

    GROMACS writes a cumulative overlap for each eigenvector in the second
    set.  With the same k modes selected in each set, the final ordinate is
    ``trace(P1 P2) / k``: the normalized squared canonical-subspace overlap.
    Unlike ``-inpr`` XPM, this consumes the numeric XVG output directly.
    """

    mode_count = int(expected_modes)
    if mode_count < 1:
        return {
            "status": "INVALID_OVERLAP",
            "reason": "the requested eigenvector mode count must be positive",
            "expected_modes": mode_count,
        }

    rows: list[tuple[float, float]] = []
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        return {"status": "INSUFFICIENT_DATA", "reason": f"gmx anaeig -over XVG could not be read: {exc}"}
    for line_number, raw_line in enumerate(lines, start=1):
        line = raw_line.strip()
        if not line or line.startswith(("#", "@")):
            continue
        fields = line.split()
        if len(fields) != 2:
            return {
                "status": "INVALID_OVERLAP",
                "reason": "gmx anaeig -over must contain exactly two numeric columns",
                "line": line_number,
            }
        try:
            mode_index, overlap = (float(value) for value in fields)
        except ValueError:
            return {
                "status": "INVALID_OVERLAP",
                "reason": "gmx anaeig -over contains a nonnumeric data row",
                "line": line_number,
            }
        if not math.isfinite(mode_index) or not math.isfinite(overlap):
            return {
                "status": "INVALID_OVERLAP",
                "reason": "gmx anaeig -over contains nonfinite values",
                "line": line_number,
            }
        rows.append((mode_index, overlap))

    expected_indices = [float(index) for index in range(1, mode_count + 1)]
    observed_indices = [index for index, _ in rows]
    values = [value for _, value in rows]
    if len(rows) != mode_count or not np.allclose(
        observed_indices, expected_indices, rtol=0.0, atol=1e-9,
    ):
        return {
            "status": "INCOMPATIBLE_OVERLAP_SERIES",
            "reason": "gmx anaeig -over rows do not match the requested mode range",
            "mode_indices": observed_indices,
            "expected_modes": mode_count,
        }
    if any(value < -1e-6 or value > 1.0 + 0.002 for value in values):
        return {
            "status": "INVALID_OVERLAP",
            "reason": "GROMACS subspace overlap is outside its numerical range",
            "raw_value": values[-1],
        }
    if any(current + 0.002 < previous for previous, current in zip(values, values[1:])):
        return {
            "status": "INVALID_OVERLAP",
            "reason": "GROMACS cumulative subspace overlap decreased across eigenvectors",
            "values": values,
        }
    value = float(np.clip(values[-1], 0.0, 1.0))
    return {
        "status": "CALCULATED",
        "value": value,
        "method": "final cumulative ordinate from gmx anaeig -over",
        "formula": "trace(P1 P2) / k; normalized squared canonical-subspace overlap",
        "expected_modes": mode_count,
        "mode_indices": observed_indices,
        "reported_values": values,
        "xpm_color_quantization": False,
    }


def gmx_eigenvector_subspace_overlap(
    first_path: Path,
    second_path: Path,
    *,
    expected_modes: int,
) -> dict[str, Any]:
    """Compute canonical-subspace overlap from the lossless covar TRR modes.

    GROMACS ``-over`` output is rounded to three decimals and ``-inpr`` is
    color-quantized XPM. The numeric result is calculated directly from the
    first ``k`` eigenvector frames in each TRR; ``-over`` remains an independent
    native-tool cross-check at its printed precision.
    """

    mode_count = int(expected_modes)
    if mode_count < 1:
        return {"status": "INVALID_OVERLAP", "reason": "mode count must be positive"}

    def read_modes(path: Path) -> tuple[np.ndarray | None, int, str | None]:
        try:
            with Path(path).open("rb") as stream:
                magic = stream.read(4)
        except OSError as exc:
            return None, 0, f"TRR eigenvectors could not be read: {exc}"
        if len(magic) != 4 or int.from_bytes(magic, byteorder="big") != 1993:
            return None, 0, "eigenvector output is not a GROMACS XDR/TRR file"
        try:
            from MDAnalysis.coordinates.TRR import TRRReader

            by_mode: dict[int, np.ndarray] = {}
            with TRRReader(str(path)) as reader:
                atom_count = int(reader.n_atoms)
                for timestep in reader:
                    raw_step = timestep.data.get("step")
                    if raw_step is None:
                        continue
                    step = int(raw_step)
                    if 1 <= step <= mode_count:
                        if step in by_mode:
                            return None, atom_count, f"duplicate TRR eigenvector step {step}"
                        coordinates = np.asarray(timestep.positions, dtype=float).copy()
                        if coordinates.shape != (atom_count, 3) or not np.all(
                            np.isfinite(coordinates)
                        ):
                            return None, atom_count, f"invalid TRR coordinates at mode {step}"
                        by_mode[step] = coordinates
        except (ImportError, OSError, TypeError, ValueError, OverflowError) as exc:
            return None, 0, f"TRR eigenvectors could not be read: {exc}"
        expected = set(range(1, mode_count + 1))
        if set(by_mode) != expected:
            return None, atom_count, (
                f"TRR eigenvector steps {sorted(by_mode)} do not match "
                f"requested modes {sorted(expected)}"
            )
        return np.stack([by_mode[index] for index in range(1, mode_count + 1)]), atom_count, None

    first, first_atoms, first_error = read_modes(Path(first_path))
    second, second_atoms, second_error = read_modes(Path(second_path))
    if first is None or second is None:
        return {
            "status": "INSUFFICIENT_DATA",
            "reason": first_error or second_error or "eigenvector TRR data are incomplete",
            "first_atom_count": first_atoms,
            "second_atom_count": second_atoms,
            "expected_modes": mode_count,
        }
    if first_atoms != second_atoms or first.shape != second.shape:
        return {
            "status": "PCA_SUBSPACE_COMPARISON_INCOMPATIBLE",
            "reason": "covariance eigenvector TRR atom/mode dimensions differ",
            "first_shape": list(first.shape),
            "second_shape": list(second.shape),
        }

    result = canonical_eigenvector_subspace_overlap(first, second)
    if result.get("status") != "CALCULATED":
        return result
    return {
        **result,
        "expected_modes": mode_count,
        "mode_indices": list(range(1, mode_count + 1)),
        "first_atom_count": first_atoms,
        "second_atom_count": second_atoms,
        "coordinate_source": "GROMACS TRR eigenvector coordinates (lossless format)",
    }


def canonical_eigenvector_subspace_overlap(
    first_vectors: Any,
    second_vectors: Any,
) -> dict[str, Any]:
    """Return mean squared canonical correlations between two row-vector bases."""

    first = np.asarray(first_vectors, dtype=float)
    second = np.asarray(second_vectors, dtype=float)
    if first.ndim < 2 or second.ndim < 2:
        return {"status": "INVALID_OVERLAP", "reason": "eigenvectors need mode and coordinate axes"}
    first_rows = first.reshape(first.shape[0], -1)
    second_rows = second.reshape(second.shape[0], -1)
    if (
        first_rows.shape != second_rows.shape
        or not np.all(np.isfinite(first_rows))
        or not np.all(np.isfinite(second_rows))
    ):
        return {
            "status": "PCA_SUBSPACE_COMPARISON_INCOMPATIBLE",
            "reason": "eigenvector mode counts, atom mappings, or values are incompatible",
            "first_shape": list(first.shape),
            "second_shape": list(second.shape),
        }
    mode_count = int(first_rows.shape[0])
    if mode_count < 1 or first_rows.shape[1] < mode_count:
        return {"status": "INVALID_OVERLAP", "reason": "basis has insufficient coordinate rank"}
    try:
        _, first_singular, first_vh = np.linalg.svd(first_rows, full_matrices=False)
        _, second_singular, second_vh = np.linalg.svd(second_rows, full_matrices=False)
        rank_tolerance = np.finfo(float).eps * max(first_rows.shape) * 32.0
        if (
            int(np.count_nonzero(first_singular > rank_tolerance)) != mode_count
            or int(np.count_nonzero(second_singular > rank_tolerance)) != mode_count
        ):
            return {
                "status": "INVALID_OVERLAP",
                "reason": "one covariance eigenvector set is rank-deficient",
                "expected_modes": mode_count,
            }
        first_basis = first_vh[:mode_count]
        second_basis = second_vh[:mode_count]
        canonical_correlations = np.linalg.svd(
            first_basis @ second_basis.T, compute_uv=False,
        )
    except np.linalg.LinAlgError as exc:
        return {"status": "INVALID_OVERLAP", "reason": f"SVD failed: {exc}"}
    if not np.all(np.isfinite(canonical_correlations)):
        return {"status": "INVALID_OVERLAP", "reason": "SVD returned nonfinite overlaps"}
    squared = np.square(np.clip(canonical_correlations, 0.0, 1.0))
    return {
        "status": "CALCULATED",
        "value": float(np.mean(squared)),
        "method": "mean squared canonical correlations from gmx covar TRR eigenvectors",
        "formula": "sum(svd(U1 @ U2.T)^2) / k = trace(P1 P2) / k",
        "expected_modes": mode_count,
        "canonical_correlations": [float(value) for value in canonical_correlations],
    }
