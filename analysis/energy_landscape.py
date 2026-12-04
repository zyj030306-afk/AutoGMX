"""Relative probability landscape *basin* analysis.

The existing :func:`analysis.plotting.free_energy_landscape` only renders a
PC1/PC2 probability surface. This module turns two collective coordinates that
the pipeline already writes (PC1/PC2 by default, but any XVG pair such as RMSD
vs. radius of gyration works) into a Gibbs free-energy surface via Boltzmann
inversion, then does the physically meaningful part:

* locate geometric landscape minima (FEL basins), not kinetic states;
* estimate each basin's population (fraction of frames nearest that minimum);
* map every minimum to the closest sampled frame so the representative
  structure can be extracted with ``gmx trjconv -dump <time>``.

Everything here is pure NumPy post-processing of files the analysis stage has
already produced. It issues no GROMACS command and does not touch the standard
analysis flow, so enabling it can only add outputs, never change existing ones.

设计要点（中文注释）：
* ΔG = −RT ln P，空 bin 记为 NaN，不参与找极小值；
* 先判定"局部极小"（窗口内最小），再做非极大抑制，避免同一势阱出现多个中心；
* 帧到势阱按坐标空间最近邻分配，代表帧取离阱心最近的一帧。
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

# 物理常数：气体常数（kJ/(mol·K)）与 kJ→kcal 换算。
GAS_CONSTANT_KJ = 0.008314462618
KJ_PER_KCAL = 4.184


class LandscapeError(ValueError):
    """Raised when the supplied coordinates cannot form a free-energy surface."""


def coordinate_sha256(x, y) -> str:
    """Hash the ordered coordinate pairs in an architecture-independent format."""
    import numpy as np

    pairs = np.column_stack((x, y)).astype("<f8", copy=False)
    return hashlib.sha256(pairs.tobytes()).hexdigest()


@dataclass
class Basin:
    """A geometric FEL basin; no kinetic metastability is implied."""

    rank: int
    x: float
    y: float
    delta_g_kj_mol: float
    delta_g_kcal_mol: float
    population: float
    representative_frame: int
    representative_time_ps: float | None = None


def boltzmann_free_energy(
    x: Sequence[float],
    y: Sequence[float],
    *,
    bins: int = 60,
    temperature_K: float | None = None,
) -> tuple[Any, Any, Any]:
    """Boltzmann-invert a 2-D coordinate distribution into ΔG (kJ/mol).

    Empty bins become ``NaN`` (unsampled), and the global minimum is shifted to
    zero so the surface is a relative free energy. Returns ``(F, xedges,
    yedges)`` with ``F`` shaped ``(bins, bins)`` indexed ``[x, y]``.
    """
    import numpy as np

    xs = np.asarray(x, dtype=float)
    ys = np.asarray(y, dtype=float)
    if xs.size < 2 or ys.size < 2:
        raise LandscapeError("At least two frames are required to build a landscape")
    length = min(xs.size, ys.size)
    xs, ys = xs[:length], ys[:length]
    counts, xedges, yedges = np.histogram2d(xs, ys, bins=bins)
    total = counts.sum()
    if total <= 0:
        raise LandscapeError("Coordinate histogram is empty")
    probability = counts / total
    populated = probability > 0
    free_energy = np.full(probability.shape, np.nan, dtype=float)
    # 只对采样到的 bin 计算，避免 log(0)。未知温度时仅保留无量纲概率地形。
    if temperature_K is None:
        free_energy[populated] = -np.log(probability[populated])
    else:
        free_energy[populated] = -GAS_CONSTANT_KJ * float(temperature_K) * np.log(
            probability[populated]
        )
    free_energy[populated] -= np.nanmin(free_energy)
    return free_energy, xedges, yedges


def find_minima(
    free_energy: Any,
    xedges: Any,
    yedges: Any,
    *,
    max_minima: int = 6,
    neighborhood: int = 1,
    min_separation: float | None = None,
    max_delta_g_kj_mol: float | None = None,
) -> list[tuple[float, int, int, float, float]]:
    """Locate free-energy minima as ``(delta_g, ix, iy, xcenter, ycenter)``.

    A bin qualifies when it is no greater than every finite neighbour within
    ``neighborhood`` bins (a local minimum); candidates are then greedily kept
    from lowest ΔG upward while enforcing ``min_separation`` in coordinate units
    (non-maximum suppression) so one broad well yields a single centre.
    """
    import numpy as np

    surface = np.asarray(free_energy, dtype=float)
    nx, ny = surface.shape
    xcenters = 0.5 * (np.asarray(xedges[:-1]) + np.asarray(xedges[1:]))
    ycenters = 0.5 * (np.asarray(yedges[:-1]) + np.asarray(yedges[1:]))

    candidates: list[tuple[float, int, int]] = []
    for i in range(nx):
        for j in range(ny):
            value = surface[i, j]
            if not math.isfinite(value):
                continue
            lo_i, hi_i = max(0, i - neighborhood), min(nx, i + neighborhood + 1)
            lo_j, hi_j = max(0, j - neighborhood), min(ny, j + neighborhood + 1)
            window = surface[lo_i:hi_i, lo_j:hi_j]
            finite = window[np.isfinite(window)]
            if finite.size and value <= float(finite.min()) + 1e-9:
                candidates.append((float(value), i, j))
    candidates.sort(key=lambda item: item[0])

    if min_separation is None:
        span = math.hypot(
            float(xcenters[-1] - xcenters[0]), float(ycenters[-1] - ycenters[0])
        )
        # 默认取坐标对角线的 10% 作为最小间隔：足够合并同一势阱内的相邻栅格极小，
        # 仅用于几何盆地去重，不宣称存在动力学亚稳态。
        min_separation = 0.10 * span

    selected: list[tuple[float, int, int, float, float]] = []
    for value, i, j in candidates:
        if max_delta_g_kj_mol is not None and value > max_delta_g_kj_mol:
            continue
        cx, cy = float(xcenters[i]), float(ycenters[j])
        if all(math.hypot(cx - sx, cy - sy) >= min_separation for _, _, _, sx, sy in selected):
            selected.append((value, i, j, cx, cy))
        if len(selected) >= max_minima:
            break
    return selected


def assign_frames(x: Sequence[float], y: Sequence[float], centers: Sequence[tuple[float, float]]) -> Any:
    """Return the index of the nearest basin centre for every frame."""
    import numpy as np

    xs = np.asarray(x, dtype=float)
    ys = np.asarray(y, dtype=float)
    length = min(xs.size, ys.size)
    xs, ys = xs[:length], ys[:length]
    if not len(centers):
        return np.zeros(length, dtype=int)
    matrix = np.asarray(centers, dtype=float)
    distances = (xs[:, None] - matrix[None, :, 0]) ** 2 + (ys[:, None] - matrix[None, :, 1]) ** 2
    return distances.argmin(axis=1)


def build_basins(
    x: Sequence[float],
    y: Sequence[float],
    minima: Sequence[tuple[float, int, int, float, float]],
    *,
    times_ps: Sequence[float] | None = None,
) -> list[Basin]:
    """Combine minima with frame assignment into ranked :class:`Basin` records."""
    import numpy as np

    xs = np.asarray(x, dtype=float)
    ys = np.asarray(y, dtype=float)
    length = min(xs.size, ys.size)
    xs, ys = xs[:length], ys[:length]
    times = np.asarray(times_ps, dtype=float)[:length] if times_ps is not None else None
    centers = [(cx, cy) for _, _, _, cx, cy in minima]
    nearest = assign_frames(xs, ys, centers)

    basins: list[Basin] = []
    for rank, (value, _, _, cx, cy) in enumerate(minima):
        population = float(np.mean(nearest == rank)) if len(centers) else 0.0
        distance_sq = (xs - cx) ** 2 + (ys - cy) ** 2
        representative = int(distance_sq.argmin())
        basins.append(
            Basin(
                rank=rank + 1,
                x=cx,
                y=cy,
                delta_g_kj_mol=round(float(value), 4),
                delta_g_kcal_mol=round(float(value) / KJ_PER_KCAL, 4),
                population=round(population, 4),
                representative_frame=representative,
                representative_time_ps=(
                    round(float(times[representative]), 3)
                    if times is not None and representative < times.size
                    else None
                ),
            )
        )
    return basins


def summarize_basins(basins: Sequence[Basin], coordinate_names: Sequence[str]) -> str:
    """One-line, human-readable interpretation of the detected states."""
    if not basins:
        return "No distinct free-energy minima were resolved at the chosen resolution."
    xname, yname = (list(coordinate_names) + ["coord1", "coord2"])[:2]
    parts = [
        f"basin {b.rank} at ({xname}={b.x:.3g}, {yname}={b.y:.3g}), "
        f"ΔG={b.delta_g_kj_mol:.2f} kJ/mol, pop≈{b.population * 100:.0f}%"
        for b in basins
    ]
    return (
        f"{len(basins)} geometric FEL basin(s) resolved by nearest-minimum "
        "partition: " + "; ".join(parts) + "."
    )


def plot_free_energy_surface(
    free_energy: Any,
    xedges: Any,
    yedges: Any,
    basins: Sequence[Basin],
    output_base: Path,
    *,
    coordinate_names: Sequence[str] = ("PC1", "PC2"),
) -> list[Path]:
    """Render the ΔG surface with minima annotated (SVG/PDF/TIFF/PNG)."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    from .plotting import _publication_style, _save_figure

    surface = np.asarray(free_energy, dtype=float)
    _publication_style()
    xname, yname = (list(coordinate_names) + ["PC1", "PC2"])[:2]
    fig, ax = plt.subplots(figsize=(5.6, 4.6), constrained_layout=True)
    mesh = ax.pcolormesh(xedges, yedges, surface.T, shading="auto", cmap="viridis")
    for basin in basins:
        ax.plot(basin.x, basin.y, marker="o", markersize=7, markerfacecolor="none",
                markeredgecolor="white", markeredgewidth=1.6)
        ax.annotate(str(basin.rank), (basin.x, basin.y), color="white", fontsize=9,
                    ha="center", va="center")
    ax.set_xlabel(f"{xname} projection")
    ax.set_ylabel(f"{yname} projection")
    ax.set_title("Relative landscape with geometric FEL basins")
    colorbar = fig.colorbar(mesh, ax=ax)
    colorbar.set_label(r"Relative $-RT\ln P$ on sampled bins")
    output_base.parent.mkdir(parents=True, exist_ok=True)
    outputs = _save_figure(fig, output_base)
    plt.close(fig)
    return outputs


def analyze_energy_landscape(
    coordinate_xvg: Path,
    output_base: Path,
    *,
    temperature_K: float | None = None,
    bins: int = 60,
    x_column: int | None = None,
    y_column: int | None = None,
    coordinate_names: Sequence[str] = ("PC1", "PC2"),
    second_xvg: Path | None = None,
    second_column: int = 1,
    max_minima: int = 6,
    pca_confidence: str | Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Full basin analysis for one (or two) XVG coordinate file(s).

    With a single ``coordinate_xvg`` (e.g. ``pca/pc1_pc2.xvg``) columns
    ``x_column``/``y_column`` are the two reaction coordinates. Supplying
    ``second_xvg`` instead pairs column ``x_column`` of the first file with
    column ``second_column`` of the second (e.g. RMSD vs. radius of gyration).
    Returns a JSON-serialisable summary and writes ``<base>.png/.pdf/.npz`` plus
    ``<base>.json``. Plotting failures degrade gracefully into a warning.
    """
    import numpy as np

    from .plotting import pca_projection_data, read_xvg

    primary = read_xvg(Path(coordinate_xvg))
    if second_xvg is None:
        primary = pca_projection_data(primary)
    columns = primary["columns"]
    pair_only = second_xvg is None and len(columns) == 2
    primary_diagnostics = primary.get("diagnostics", {})
    if isinstance(primary_diagnostics, dict) and (
        primary_diagnostics.get("rejected_row_count")
        or (
            primary_diagnostics.get("time_axis_status")
            not in ({"UNKNOWN", "STRICTLY_INCREASING", "NOT_APPLICABLE"}
                    if pair_only else {"UNKNOWN", "STRICTLY_INCREASING"})
        )
        or primary_diagnostics.get("nonfinite_values")
    ):
        raise LandscapeError(
            "MALFORMED_XVG_ROW or invalid primary scientific time axis; "
            "FEL calculation is blocked"
        )
    x_column = (0 if pair_only else 1) if x_column is None else x_column
    y_column = (1 if pair_only else 2) if y_column is None else y_column
    if not 0 <= x_column < len(columns):
        raise LandscapeError(f"{coordinate_xvg} lacks column {x_column}")
    times = None if pair_only else np.asarray(columns[0], dtype=float)
    x_values = np.asarray(columns[x_column], dtype=float)
    if second_xvg is not None:
        secondary = read_xvg(Path(second_xvg))
        secondary_diagnostics = secondary.get("diagnostics", {})
        if isinstance(secondary_diagnostics, dict) and (
            secondary_diagnostics.get("rejected_row_count")
            or secondary_diagnostics.get("time_axis_status") not in {"UNKNOWN", "STRICTLY_INCREASING"}
            or secondary_diagnostics.get("nonfinite_values")
        ):
            raise LandscapeError(
                "MALFORMED_XVG_ROW or invalid secondary scientific time axis; "
                "FEL calculation is blocked"
            )
        if len(secondary["columns"]) <= second_column:
            raise LandscapeError(f"{second_xvg} lacks column {second_column}")
        y_values = np.asarray(secondary["columns"][second_column], dtype=float)
        if not columns or not secondary["columns"]:
            raise LandscapeError("COORDINATE_TIME_AXIS_MISMATCH: missing timestamp columns")
        time_a = np.asarray(columns[0], dtype=float)
        time_b = np.asarray(secondary["columns"][0], dtype=float)
        if time_a.shape != time_b.shape or not np.allclose(
            time_a, time_b, rtol=0.0, atol=1e-6, equal_nan=False,
        ):
            raise LandscapeError(
                "COORDINATE_TIME_AXIS_MISMATCH: paired XVG timestamps differ; "
                "implicit row truncation/interpolation is forbidden"
            )
    else:
        if not 0 <= y_column < len(columns):
            raise LandscapeError(f"{coordinate_xvg} lacks column {y_column}")
        y_values = np.asarray(columns[y_column], dtype=float)

    if x_values.size != y_values.size:
        raise LandscapeError(
            "COORDINATE_TIME_AXIS_MISMATCH: paired coordinate lengths differ"
        )
    length = x_values.size
    x_values, y_values = x_values[:length], y_values[:length]
    if times is not None:
        times = times[:length]

    from .fel_surface import surface_from_coordinates

    surface = surface_from_coordinates(
        x_values, y_values, source=Path(coordinate_xvg),
        x_column=x_column, y_column=(second_column if second_xvg is not None else y_column),
        bins=bins, temperature_K=temperature_K, second_source=second_xvg,
    )
    free_energy, xedges, yedges = (
        surface.free_energy, surface.xedges, surface.yedges,
    )
    minima = find_minima(free_energy, xedges, yedges, max_minima=max_minima)
    basins = build_basins(x_values, y_values, minima, times_ps=times)

    output_base.parent.mkdir(parents=True, exist_ok=True)
    outputs: list[str] = []
    warnings: list[str] = []
    try:
        outputs.extend(
            str(item)
            for item in plot_free_energy_surface(
                free_energy, xedges, yedges, basins, output_base,
                coordinate_names=coordinate_names,
            )
        )
    except Exception as exc:  # 绘图失败不应丢弃数值结果。
        warnings.append(f"landscape plot: {exc}")

    npz = output_base.with_suffix(".npz")
    np.savez_compressed(npz, free_energy=free_energy, xedges=xedges, yedges=yedges,
                        energy_unit="dimensionless" if temperature_K is None else "kJ/mol",
                        coordinate_sha256=coordinate_sha256(x_values, y_values))
    outputs.append(str(npz))

    if isinstance(pca_confidence, dict):
        pca_assessment = dict(pca_confidence)
        pca_level = str(
            pca_assessment.get("level")
            or pca_assessment.get("confidence")
            or "INSUFFICIENT_DATA"
        ).upper()
    elif pca_confidence is None:
        pca_assessment = {"level": "NOT_RECORDED", "reasons": ["no PCA confidence evidence supplied"]}
        pca_level = "NOT_RECORDED"
    else:
        pca_level = str(pca_confidence).upper()
        pca_assessment = {"level": pca_level}
    fel_confidence = (
        "LOW" if pca_level in {"LOW", "INSUFFICIENT_DATA"}
        else "MODERATE" if pca_level in {"MODERATE", "NOT_RECORDED"}
        else "HIGH"
    )
    summary = {
        "coordinates": list(coordinate_names),
        "temperature_K": None if temperature_K is None else float(temperature_K),
        "landscape_units": (
            "dimensionless_-ln_probability" if temperature_K is None else "kJ/mol_relative"
        ),
        "bins": int(bins),
        "n_frames": int(length),
        "basins": [asdict(basin) for basin in basins],
        "interpretation": summarize_basins(basins, coordinate_names),
        "population_definition": "nearest-minimum partition population",
        "confidence_assessment": fel_confidence,
        "FELConfidenceAssessment": {
            "level": fel_confidence,
            "source": "PCAConfidenceAssessment",
            "pca": pca_assessment,
            "interpretation": (
                "relative conformational free-energy landscape on a 2D projection; "
                "geometric basins are not kinetic stable/metastable states"
            ),
        },
        "pca_confidence": pca_assessment,
        "outputs": outputs,
        "warnings": warnings,
    }
    json_path = output_base.with_suffix(".json")
    import json

    json_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    summary["summary_json"] = str(json_path)
    return summary
