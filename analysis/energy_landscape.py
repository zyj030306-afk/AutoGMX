"""Free-energy landscape *basin* analysis (0.5.5, additive).

The existing :func:`analysis.plotting.free_energy_landscape` only renders a
PC1/PC2 probability surface. This module turns two collective coordinates that
the pipeline already writes (PC1/PC2 by default, but any XVG pair such as RMSD
vs. radius of gyration works) into a Gibbs free-energy surface via Boltzmann
inversion, then does the physically meaningful part:

* locate the free-energy *minima* — the metastable conformational states;
* estimate each state's population (fraction of frames nearest that minimum);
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

import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Sequence

# 物理常数：气体常数（kJ/(mol·K)）与 kJ→kcal 换算。
GAS_CONSTANT_KJ = 0.008314462618
KJ_PER_KCAL = 4.184


class LandscapeError(ValueError):
    """Raised when the supplied coordinates cannot form a free-energy surface."""


@dataclass
class Basin:
    """A single free-energy minimum (metastable state)."""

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
    temperature_K: float = 300.0,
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
    # 只对采样到的 bin 计算 ΔG，避免 log(0)。
    free_energy[populated] = -GAS_CONSTANT_KJ * float(temperature_K) * np.log(probability[populated])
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
        # 又能区分真正被势垒隔开的亚稳态。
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
    return f"{len(basins)} metastable state(s): " + "; ".join(parts) + "."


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
    ax.set_title("Free-energy landscape with metastable states")
    colorbar = fig.colorbar(mesh, ax=ax)
    colorbar.set_label(r"$\Delta G = -RT\ln P$ (kJ mol$^{-1}$)")
    output_base.parent.mkdir(parents=True, exist_ok=True)
    outputs = _save_figure(fig, output_base)
    plt.close(fig)
    return outputs


def analyze_energy_landscape(
    coordinate_xvg: Path,
    output_base: Path,
    *,
    temperature_K: float = 300.0,
    bins: int = 60,
    x_column: int = 1,
    y_column: int = 2,
    coordinate_names: Sequence[str] = ("PC1", "PC2"),
    second_xvg: Path | None = None,
    second_column: int = 1,
    max_minima: int = 6,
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

    from .plotting import read_xvg

    primary = read_xvg(Path(coordinate_xvg))
    columns = primary["columns"]
    if len(columns) <= x_column:
        raise LandscapeError(f"{coordinate_xvg} lacks column {x_column}")
    times = np.asarray(columns[0], dtype=float)
    x_values = np.asarray(columns[x_column], dtype=float)
    if second_xvg is not None:
        secondary = read_xvg(Path(second_xvg))
        if len(secondary["columns"]) <= second_column:
            raise LandscapeError(f"{second_xvg} lacks column {second_column}")
        y_values = np.asarray(secondary["columns"][second_column], dtype=float)
    else:
        if len(columns) <= y_column:
            raise LandscapeError(f"{coordinate_xvg} lacks column {y_column}")
        y_values = np.asarray(columns[y_column], dtype=float)

    length = min(times.size, x_values.size, y_values.size)
    times, x_values, y_values = times[:length], x_values[:length], y_values[:length]

    free_energy, xedges, yedges = boltzmann_free_energy(
        x_values, y_values, bins=bins, temperature_K=temperature_K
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
    np.savez_compressed(npz, free_energy=free_energy, xedges=xedges, yedges=yedges)
    outputs.append(str(npz))

    summary = {
        "coordinates": list(coordinate_names),
        "temperature_K": float(temperature_K),
        "bins": int(bins),
        "n_frames": int(length),
        "basins": [asdict(basin) for basin in basins],
        "interpretation": summarize_basins(basins, coordinate_names),
        "outputs": outputs,
        "warnings": warnings,
    }
    json_path = output_base.with_suffix(".json")
    import json

    json_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    summary["summary_json"] = str(json_path)
    return summary
