"""Residue-level matrix analyses: dynamic cross-correlation and distance maps.

These implement two analyses commonly requested for protein dynamics and
featured by community GROMACS analysis skills:

* DCCM - the Cα dynamic cross-correlation matrix, derived from the mass-weighted
  covariance that ``gmx covar -ascii`` writes for the C-alpha selection.
* RDCM - the residue mean smallest-distance / contact matrix that ``gmx mdmat``
  writes as an XPM image.

The heavy scientific tools stay native GROMACS; this module only reads their
outputs and renders publication-resolution figures, matching AutoGMX's
"real gmx, dependency-light post-processing" design.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


def _same_shape_arrays(matrices):
    """Return finite float arrays after enforcing one scientific axis shape."""
    import numpy as np

    arrays = [np.asarray(matrix, dtype=float) for matrix in matrices]
    if not arrays:
        raise ValueError("At least one matrix is required")
    shape = arrays[0].shape
    if len(shape) != 2 or any(array.shape != shape for array in arrays):
        raise ValueError("All replica matrices must have the same two-dimensional shape")
    if any(not np.isfinite(array).all() for array in arrays):
        raise ValueError("Replica matrices must contain only finite values")
    return arrays


def equal_mean_matrices(matrices):
    """Average same-shape per-replica matrices with one equal vote per replica."""
    import numpy as np

    arrays = _same_shape_arrays(matrices)
    return np.mean(np.stack(arrays, axis=0), axis=0)


def fisher_z_mean_dccm(matrices):
    """Fisher-z average independently calculated DCCMs.

    DCCM covariance is never calculated across a concatenated replica boundary.
    Each input is a complete per-replica correlation matrix; only the resulting
    correlation coefficients are combined here.
    """
    import numpy as np

    arrays = _same_shape_arrays(matrices)
    if arrays[0].shape[0] != arrays[0].shape[1]:
        raise ValueError("DCCM matrices must be square")
    clipped = [np.clip(array, -0.999999, 0.999999) for array in arrays]
    result = np.tanh(np.mean(np.stack([np.arctanh(item) for item in clipped]), axis=0))
    np.fill_diagonal(result, 1.0)
    return np.clip(result, -1.0, 1.0)


def read_gmx_ascii_covariance(path: Path):
    """Read the flat 3N x 3N covariance matrix written by ``gmx covar -ascii``."""
    import numpy as np

    values = np.fromstring(
        " ".join(
            line for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
            if line.strip() and not line.lstrip().startswith(("#", "@"))
        ),
        sep=" ",
    )
    size = int(round(float(values.size) ** 0.5))
    if size == 0 or size * size != values.size or size % 3 != 0:
        raise ValueError(
            f"Covariance file {path} does not contain a square 3N x 3N matrix ({values.size} values)"
        )
    return values.reshape(size, size)


def dccm_from_covariance(covariance):
    """Return the N x N Cα cross-correlation matrix from a 3N x 3N covariance.

    ``C_ij = <Δr_i · Δr_j>`` is the trace of each 3x3 block, and the normalized
    cross-correlation is ``C_ij / sqrt(C_ii · C_jj)`` in ``[-1, 1]``.
    """
    import numpy as np

    covariance = np.asarray(covariance, dtype=float)
    n3 = covariance.shape[0]
    if covariance.ndim != 2 or covariance.shape[0] != covariance.shape[1] or n3 % 3:
        raise ValueError("Covariance must be a square 3N x 3N matrix")
    residues = n3 // 3
    blocks = covariance.reshape(residues, 3, residues, 3)
    dot = np.einsum("iaja->ij", blocks)  # sum over the shared xyz axis: <Δr_i · Δr_j>
    diagonal = np.sqrt(np.clip(np.diag(dot), a_min=1e-12, a_max=None))
    dccm = dot / np.outer(diagonal, diagonal)
    return np.clip(dccm, -1.0, 1.0)


def parse_xpm_matrix(path: Path):
    """Parse a GROMACS XPM image (e.g. ``gmx mdmat -mean``) into a numeric matrix.

    Rows are flipped so index 0 is the first residue, matching an ascending axis.
    """
    import numpy as np

    quoted: list[str] = []
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if stripped.startswith('"'):
            end = stripped.find('"', 1)
            if end > 0:
                quoted.append(stripped)
    if not quoted:
        raise ValueError(f"No XPM string records found in {path}")
    header = quoted[0][1:quoted[0].find('"', 1)].split()
    width, height, ncolors, cpp = (int(header[0]), int(header[1]), int(header[2]), int(header[3]))
    colors: dict[str, float] = {}
    for entry in quoted[1:1 + ncolors]:
        code = entry[1:1 + cpp]
        value = float("nan")
        if "/*" in entry:
            comment = entry[entry.find("/*") + 2:]
            first = comment.find('"')
            second = comment.find('"', first + 1)
            if second > first >= 0:
                try:
                    value = float(comment[first + 1:second])
                except ValueError:
                    value = float("nan")
        colors[code] = value
    rows = quoted[1 + ncolors:1 + ncolors + height]
    matrix = np.full((height, width), np.nan)
    for r, entry in enumerate(rows):
        pixels = entry[1:1 + width * cpp]
        for c in range(width):
            matrix[r, c] = colors.get(pixels[c * cpp:(c + 1) * cpp], np.nan)
    return np.flipud(matrix)


def plot_matrix(
    matrix,
    output_base: Path,
    *,
    title: str,
    cmap: str,
    cbar_label: str,
    vmin: float | None = None,
    vmax: float | None = None,
) -> list[Path]:
    """Render a residue matrix as SVG/PDF/TIFF/PNG plus raw ``.npz``."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    from .plotting import _publication_style, _save_figure

    output_base = Path(output_base)
    output_base.parent.mkdir(parents=True, exist_ok=True)
    _publication_style()
    fig, ax = plt.subplots(figsize=(5.6, 4.8), constrained_layout=True)
    image = ax.imshow(
        matrix, origin="lower", cmap=cmap, vmin=vmin, vmax=vmax,
        aspect="equal", interpolation="nearest",
    )
    ax.set_xlabel("Residue index")
    ax.set_ylabel("Residue index")
    ax.set_title(title)
    fig.colorbar(image, ax=ax).set_label(cbar_label)
    outputs = _save_figure(fig, output_base)
    plt.close(fig)
    table = output_base.with_suffix(".npz")
    np.savez_compressed(table, matrix=np.asarray(matrix))
    return [*outputs, table]


def dccm_summary(dccm) -> dict[str, Any]:
    """Report simple, interpretable descriptors of a DCCM matrix."""
    import numpy as np

    dccm = np.asarray(dccm, dtype=float)
    off_diagonal = dccm[~np.eye(dccm.shape[0], dtype=bool)]
    return {
        "residues": int(dccm.shape[0]),
        "max_positive_correlation": float(np.nanmax(off_diagonal)) if off_diagonal.size else 0.0,
        "max_anticorrelation": float(np.nanmin(off_diagonal)) if off_diagonal.size else 0.0,
        "mean_absolute_correlation": float(np.nanmean(np.abs(off_diagonal))) if off_diagonal.size else 0.0,
    }
