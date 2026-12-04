"""Pair PCA coordinates with recorded times and identify a sampled FEL frame."""

from __future__ import annotations

import csv
from dataclasses import dataclass

import numpy as np

from .energy_landscape import LandscapeError, coordinate_sha256
from .plotting import read_xvg, read_xvg_text


@dataclass(frozen=True)
class ProjectionFrame:
    time_ps: float
    x: float
    y: float
    replica: int = 1
    frame_index: int | None = None


def write_timed_pca_projection(pair_xvg, time_xvg, output):
    """Pair two projections from the same anaeig invocation by PC values."""
    def columns(data):
        if data["diagnostics"]["rejected_row_count"] or data["diagnostics"]["nonfinite_values"]:
            raise LandscapeError("PCA projection contains malformed or nonfinite rows")
        return np.asarray(data["columns"], dtype=float).T

    coordinates = columns(read_xvg(pair_xvg))
    blocks = [[]]
    for line in time_xvg.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if line == "&":
            blocks.append([])
        elif line and not line.startswith(("@", "#")):
            blocks[-1].append(line)
    sets = [columns(read_xvg_text("\n".join(block), source=time_xvg)) for block in blocks if block]
    if len(sets) == 1:
        records = sets[0]
    elif (len(sets) == 2 and all(values.shape == (len(coordinates), 2) for values in sets)
          and np.array_equal(sets[0][:, 0], sets[1][:, 0])):
        records = np.column_stack((sets[0], sets[1][:, 1]))
    else:
        raise LandscapeError("PCA -proj PC1 and PC2 series do not share the same time axis")
    if (records.shape != (len(coordinates), 3) or coordinates.shape[1] != 2
            or not np.all(np.diff(records[:, 0]) > 0)
            or not np.allclose(coordinates, records[:, 1:], rtol=6e-6, atol=5.1e-6)):
        raise LandscapeError("PCA -proj and -2d outputs do not have matching coordinates and a unique time axis")
    with output.open("w", newline="", encoding="ascii") as handle:
        writer = csv.writer(handle)
        writer.writerow(["time_ps", "x", "y"])
        writer.writerows(zip(records[:, 0], coordinates[:, 0], coordinates[:, 1]))


def read_projection_frames(path):
    """Read time-mapped coordinates or the native ensemble PCA table."""
    records = []
    last = {}
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        fields = reader.fieldnames or []
        ensemble = {"replica", "replica_frame", "original_time_ps", "pc1", "pc2"}.issubset(fields)
        if not ensemble and not {"time_ps", "x", "y"}.issubset(fields):
            raise LandscapeError("投影 CSV 需要 time_ps,x,y 或 AutoGMX 多重复 PCA 表头。")
        if len(fields) != len(set(fields)):
            raise LandscapeError("投影 CSV 包含重复列名。")
        for row in reader:
            try:
                if ensemble:
                    record = ProjectionFrame(float(row["original_time_ps"]), float(row["pc1"]),
                                             float(row["pc2"]), int(row["replica"]), int(row["replica_frame"]))
                else:
                    frame = int(row["frame_number"]) - 1 if "frame_number" in fields else None
                    record = ProjectionFrame(float(row["time_ps"]), float(row["x"]), float(row["y"]), frame_index=frame)
            except (ValueError, TypeError) as exc:
                raise LandscapeError(f"投影 CSV 第 {reader.line_num} 行包含无效的坐标、时间或帧号。") from exc
            previous = last.get(record.replica)
            if (None in row or record.replica < 1 or not np.isfinite((record.time_ps, record.x, record.y)).all()
                    or (record.frame_index is not None and record.frame_index < 0)
                    or (previous is not None and (record.time_ps <= previous.time_ps
                        or (record.frame_index is not None and record.frame_index <= previous.frame_index)))):
                raise LandscapeError(f"投影 CSV 第 {reader.line_num} 行无效；每个副本的时间和帧号须严格递增。")
            last[record.replica] = record
            records.append(record)
    if not records:
        raise LandscapeError("投影 CSV 没有可用帧。")
    return records


def read_fel_histogram(path, *, legacy_grid_kj_mol):
    grid = np.load(path, allow_pickle=False)
    if isinstance(grid, np.ndarray):
        raise LandscapeError("FEL 网格须为 NPZ 文件。")
    with grid:
        surface, xedges, yedges = (np.asarray(grid[key], dtype=float) for key in ("free_energy", "xedges", "yedges"))
        unit = grid["energy_unit"].item() if "energy_unit" in grid else None
        coordinates = grid["coordinate_sha256"].item() if "coordinate_sha256" in grid else None
    if (not all(edge.ndim == 1 and len(edge) >= 2 and np.isfinite(edge).all() and np.all(np.diff(edge) > 0)
                for edge in (xedges, yedges))
            or surface.shape != (len(xedges) - 1, len(yedges) - 1)
            or np.isinf(surface).any() or not np.isfinite(surface).any()):
        raise LandscapeError("FEL 网格维度、箱边界或自由能值无效。")
    if unit is None and legacy_grid_kj_mol:
        unit = "kJ/mol"
    if unit not in {"kJ/mol", "dimensionless"}:
        raise LandscapeError("FEL 网格缺少有效单位。旧版网格须先查同名 JSON，确认 kJ/mol 后勾选旧版单位选项。")
    return surface, xedges, yedges, unit, coordinates


def select_fel_frame(records, surface, xedges, yedges, *, replica, bounds, max_energy, coordinate_digest=None):
    """Rank real samples by bin energy then distance in fractional bin widths."""
    x, y = np.array([(record.x, record.y) for record in records]).T
    if coordinate_digest is not None and coordinate_sha256(x, y) != coordinate_digest:
        raise LandscapeError("投影坐标校验值与 FEL 网格不一致，请选择同一次分析的产物。")
    for values, edges in ((x, xedges), (y, yedges)):
        # Older ensemble CSV exports used 12 significant digits. Allow their
        # endpoint rounding without clamping genuinely off-grid coordinates.
        for edge in (edges[0], edges[-1]):
            values[np.isclose(values, edge, rtol=5e-12, atol=0)] = edge
    ix, iy = (np.minimum(np.searchsorted(edges, values, side="right") - 1, len(edges) - 2)
              for values, edges in ((x, xedges), (y, yedges)))
    if np.any((x < xedges[0]) | (x > xedges[-1]) | (y < yedges[0]) | (y > yedges[-1])):
        raise LandscapeError("投影坐标超出 FEL 直方图边界，请选择配套的网格与完整投影表。")
    counts = np.zeros(surface.shape, dtype=np.int64)
    np.add.at(counts, (ix, iy), 1)
    finite = np.isfinite(surface)
    if not np.array_equal(counts > 0, finite):
        raise LandscapeError("投影的占用箱与 FEL 网格不一致，请选择同一次分析的产物。")
    energy = surface[ix, iy] - np.min(surface[finite])
    eligible = np.fromiter((record.replica == replica for record in records), dtype=bool, count=len(records))
    if bounds is not None:
        xmin, xmax, ymin, ymax = bounds
        eligible &= (x >= xmin) & (x <= xmax) & (y >= ymin) & (y <= ymax)
    if max_energy is not None:
        eligible &= energy <= max_energy
    candidates = np.flatnonzero(eligible)
    if not candidates.size:
        raise LandscapeError("所选副本、坐标区域和能量上限内没有真实采样帧。")
    dx = (x - xedges[ix]) / (xedges[ix + 1] - xedges[ix]) - 0.5
    dy = (y - yedges[iy]) / (yedges[iy + 1] - yedges[iy]) - 0.5
    order = np.lexsort((candidates, dx[candidates] ** 2 + dy[candidates] ** 2, energy[candidates]))
    best = candidates[order[0]]
    return records[best], float(energy[best]), (int(ix[best]), int(iy[best])), int(len(candidates))
